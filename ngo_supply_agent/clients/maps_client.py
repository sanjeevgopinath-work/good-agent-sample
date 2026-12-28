"""Production async Google Maps Platform client.

Integrates three Google Maps Platform endpoints with cost & resilience controls:
1. Geocoding API (`geocode/json`) for resolving NGO delivery addresses/districts.
2. Places API (New) (`places:searchNearby`) with strict `X-Goog-FieldMask` to
   keep requests on lower billing SKUs and verify live physical status.
3. Routes API v2 (`distanceMatrix/v2:computeRouteMatrix`) with batched origin
   matrices, traffic-aware ETAs, and deterministic Haversine fallback.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Sequence
from typing import Any

import httpx

from ngo_supply_agent.clients.protocols import BackendClientError
from ngo_supply_agent.config import Settings
from ngo_supply_agent.schemas.domain import (
    GeoPoint,
    NearbyPlaceVerification,
    RouteQuote,
    SupplyCategory,
    UrgencyLevel,
    VendorCandidate,
)
from ngo_supply_agent.schemas.envelopes import ToolErrorCode

logger = logging.getLogger(__name__)

_GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
_PLACES_NEARBY_URL = "https://places.googleapis.com/v1/places:searchNearby"
_ROUTES_MATRIX_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"

_PLACES_FIELD_MASK = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.location",
        "places.businessStatus",
        "places.rating",
        "places.userRatingCount",
        "places.primaryType",
    ]
)

_ROUTES_FIELD_MASK = "originIndex,destinationIndex,duration,distanceMeters,status,condition"

_CATEGORY_TO_PLACE_TYPES: dict[SupplyCategory, list[str]] = {
    SupplyCategory.MEDICAL_KIT: ["pharmacy", "drugstore", "hospital"],
    SupplyCategory.RATION_PACK: ["wholesaler", "grocery_store", "supermarket"],
    SupplyCategory.HYGIENE_KIT: ["drugstore", "supermarket"],
    SupplyCategory.WATER_PURIFICATION: ["hardware_store", "supermarket"],
    SupplyCategory.SHELTER_BLANKET: ["home_goods_store", "department_store"],
    SupplyCategory.MATERNAL_CARE: ["pharmacy", "hospital"],
}

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Computes great-circle distance in kilometers between two WGS84 points."""
    earth_radius_km = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * earth_radius_km * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def estimate_transport_cost_usd(distance_km: float, urgency: UrgencyLevel) -> float:
    """Deterministic freight estimator combining base dispatch + per-km rate."""
    base_dispatch = {
        UrgencyLevel.EMERGENCY_24H: 28.0,
        UrgencyLevel.URGENT_72H: 18.0,
        UrgencyLevel.STANDARD_7D: 12.0,
    }[urgency]
    per_km_rate = {
        UrgencyLevel.EMERGENCY_24H: 1.15,
        UrgencyLevel.URGENT_72H: 0.75,
        UrgencyLevel.STANDARD_7D: 0.55,
    }[urgency]
    return round(base_dispatch + distance_km * per_km_rate, 2)


def _parse_duration_minutes(duration_str: str | None) -> float:
    """Parses protobuf Duration strings like '1845s' into minutes."""
    if not duration_str:
        return 0.0
    stripped = duration_str.strip()
    if stripped.endswith("s"):
        try:
            return round(float(stripped[:-1]) / 60.0, 1)
        except ValueError:
            return 0.0
    return 0.0


class GoogleMapsClient:
    """Async Google Maps Platform implementation of `MapsLogisticsClient`."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._external_http_client = http_client

    def _require_api_key(self) -> str:
        if self._settings.google_maps_api_key is None:
            raise BackendClientError(
                "GOOGLE_MAPS_API_KEY is not configured.",
                error_code=ToolErrorCode.MAPS_API_ERROR,
                recovery_hint="Set GOOGLE_MAPS_API_KEY (or Secret Manager mount) or switch NGO_DATA_BACKEND=mock.",
            )
        value = self._settings.google_maps_api_key.get_secret_value().strip()
        if not value:
            raise BackendClientError(
                "GOOGLE_MAPS_API_KEY is empty.",
                error_code=ToolErrorCode.MAPS_API_ERROR,
                recovery_hint="Provide a non-empty Google Maps API key.",
            )
        return value

    async def _request_with_retry(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        attempts = self._settings.maps_max_retries + 1
        last_error: Exception | None = None

        async def _send(client: httpx.AsyncClient) -> Any:
            nonlocal last_error
            for attempt in range(attempts):
                try:
                    response = await client.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        headers=headers,
                    )
                    if response.status_code in _RETRYABLE_STATUS_CODES:
                        if attempt < attempts - 1:
                            backoff = 0.25 * (2**attempt)
                            await asyncio.sleep(backoff)
                            continue
                        response.raise_for_status()
                    response.raise_for_status()
                    return response.json()
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = exc
                    if attempt < attempts - 1:
                        await asyncio.sleep(0.25 * (2**attempt))
                        continue
                    raise BackendClientError(
                        f"Google Maps transport error calling {url}: {type(exc).__name__}",
                        error_code=ToolErrorCode.MAPS_API_ERROR,
                        recovery_hint="Retry the request or fall back to approximate distance.",
                    ) from exc
                except httpx.HTTPStatusError as exc:
                    raise BackendClientError(
                        f"Google Maps API returned HTTP {exc.response.status_code}.",
                        error_code=ToolErrorCode.MAPS_API_ERROR,
                        recovery_hint="Verify Google Maps API key quotas and enabled APIs.",
                    ) from exc
            raise BackendClientError(
                f"Google Maps API failed after {attempts} attempts: {last_error}",
                error_code=ToolErrorCode.MAPS_API_ERROR,
                recovery_hint="Retry later or verify Maps Platform connectivity.",
            )

        if self._external_http_client is not None:
            return await _send(self._external_http_client)

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self._settings.maps_timeout_seconds)
        ) as client:
            return await _send(client)

    async def geocode_location(self, *, location_query: str) -> GeoPoint | None:
        """Resolves a location string via the Google Maps Geocoding API."""
        api_key = self._require_api_key()
        payload = await self._request_with_retry(
            "GET",
            _GEOCODE_URL,
            params={"address": location_query, "key": api_key},
        )
        status = payload.get("status")
        if status == "ZERO_RESULTS":
            return None
        if status != "OK":
            raise BackendClientError(
                f"Google Maps Geocoding failed with status={status!r}.",
                error_code=ToolErrorCode.MAPS_API_ERROR,
                recovery_hint="Ask the NGO for a more specific city, district, or postal code.",
            )

        result = payload["results"][0]
        loc = result["geometry"]["location"]
        city: str | None = None
        region: str | None = None
        country_code: str | None = None
        for comp in result.get("address_components", []):
            comp_types = set(comp.get("types", []))
            if "locality" in comp_types:
                city = comp.get("long_name")
            elif "administrative_area_level_1" in comp_types:
                region = comp.get("long_name")
            elif "country" in comp_types:
                country_code = comp.get("short_name")

        return GeoPoint(
            latitude=float(loc["lat"]),
            longitude=float(loc["lng"]),
            formatted_address=str(result["formatted_address"]),
            city=city,
            region=region,
            country_code=country_code,
            place_id=result.get("place_id"),
        )

    async def search_nearby_supply_places(
        self,
        *,
        origin: GeoPoint,
        categories: Sequence[SupplyCategory],
        radius_km: float,
    ) -> list[NearbyPlaceVerification]:
        """Searches nearby supply venues via Places API (New) with a minimal FieldMask."""
        api_key = self._require_api_key()
        included_types: list[str] = []
        for cat in categories:
            for ptype in _CATEGORY_TO_PLACE_TYPES.get(cat, []):
                if ptype not in included_types:
                    included_types.append(ptype)

        body = {
            "includedTypes": included_types[:10] or ["pharmacy", "grocery_store"],
            "maxResultCount": 15,
            "locationRestriction": {
                "circle": {
                    "center": {
                        "latitude": origin.latitude,
                        "longitude": origin.longitude,
                    },
                    "radius": min(radius_km * 1000.0, 50_000.0),
                }
            },
        }
        headers = {
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": _PLACES_FIELD_MASK,
            "Content-Type": "application/json",
        }
        payload = await self._request_with_retry(
            "POST",
            _PLACES_NEARBY_URL,
            json_body=body,
            headers=headers,
        )
        places: list[NearbyPlaceVerification] = []
        for raw in payload.get("places", []):
            loc = raw.get("location", {})
            display = raw.get("displayName", {})
            places.append(
                NearbyPlaceVerification(
                    place_id=str(raw.get("id", "")),
                    name=str(display.get("text", "Unknown Place")),
                    formatted_address=str(raw.get("formattedAddress", "")),
                    latitude=float(loc.get("latitude", origin.latitude)),
                    longitude=float(loc.get("longitude", origin.longitude)),
                    business_status=str(raw.get("businessStatus", "OPERATIONAL")),
                    google_rating=raw.get("rating"),
                    user_rating_count=int(raw.get("userRatingCount") or 0),
                    primary_type=raw.get("primaryType"),
                )
            )
        return places

    async def compute_route_matrix(
        self,
        *,
        destination: GeoPoint,
        vendors: Sequence[VendorCandidate],
        urgency: UrgencyLevel,
    ) -> list[RouteQuote]:
        """Computes road distance and ETA from each candidate vendor to the NGO site."""
        if not vendors:
            return []

        api_key = self._require_api_key()
        origins = [
            {
                "waypoint": {
                    "location": {
                        "latLng": {
                            "latitude": v.location.latitude,
                            "longitude": v.location.longitude,
                        }
                    }
                }
            }
            for v in vendors
        ]
        body = {
            "origins": origins,
            "destinations": [
                {
                    "waypoint": {
                        "location": {
                            "latLng": {
                                "latitude": destination.latitude,
                                "longitude": destination.longitude,
                            }
                        }
                    }
                }
            ],
            "travelMode": "DRIVE",
            "routingPreference": (
                "TRAFFIC_AWARE"
                if urgency == UrgencyLevel.EMERGENCY_24H
                else "TRAFFIC_UNAWARE"
            ),
        }
        headers = {
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": _ROUTES_FIELD_MASK,
            "Content-Type": "application/json",
        }
        elements = await self._request_with_retry(
            "POST",
            _ROUTES_MATRIX_URL,
            json_body=body,
            headers=headers,
        )

        quotes_by_idx: dict[int, RouteQuote] = {}
        for elem in elements if isinstance(elements, list) else []:
            origin_idx = elem.get("originIndex")
            if origin_idx is None or not (0 <= origin_idx < len(vendors)):
                continue
            vendor = vendors[origin_idx]
            if elem.get("condition") == "ROUTE_EXISTS" and elem.get("distanceMeters") is not None:
                distance_km = round(float(elem["distanceMeters"]) / 1000.0, 2)
                duration_min = _parse_duration_minutes(elem.get("duration"))
                quotes_by_idx[origin_idx] = RouteQuote(
                    vendor_id=vendor.vendor_id,
                    distance_km=distance_km,
                    duration_minutes=duration_min,
                    estimated_transport_cost_usd=estimate_transport_cost_usd(
                        distance_km, urgency
                    ),
                    route_source="google_maps_routes_v2",
                )

        # Graceful deterministic fallback for any origin that lacked a route element
        results: list[RouteQuote] = []
        for idx, vendor in enumerate(vendors):
            if idx in quotes_by_idx:
                results.append(quotes_by_idx[idx])
            else:
                road_km = round(
                    haversine_km(
                        vendor.location.latitude,
                        vendor.location.longitude,
                        destination.latitude,
                        destination.longitude,
                    )
                    * 1.25,
                    2,
                )
                results.append(
                    RouteQuote(
                        vendor_id=vendor.vendor_id,
                        distance_km=road_km,
                        duration_minutes=round((road_km / 32.0) * 60.0, 1),
                        estimated_transport_cost_usd=estimate_transport_cost_usd(
                            road_km, urgency
                        ),
                        route_source="haversine_fallback",
                    )
                )
        return results

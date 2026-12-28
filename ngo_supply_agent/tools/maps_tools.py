"""Google Maps Platform ADK tools (Geocoding, Places Verification, Routes Matrix).

Design principles:
- Strict input validation with actionable `recovery_hint` messages.
- Large/structured results are persisted into typed session state keys so
  downstream deterministic agents consume exact objects without LLM re-copying.
- Tool returns remain concise and token-efficient.
"""

from __future__ import annotations

from typing import Any

from google.adk.tools.tool_context import ToolContext

from ngo_supply_agent.clients.protocols import BackendClientError
from ngo_supply_agent.clients.registry import ClientRegistry
from ngo_supply_agent.context.state import (
    StateKeys,
    read_model,
    read_model_list,
    serialize_model,
    serialize_model_list,
)
from ngo_supply_agent.observability.telemetry import traced_operation
from ngo_supply_agent.schemas.domain import (
    GeoPoint,
    SupplyCategory,
    UrgencyLevel,
    VendorCandidate,
)
from ngo_supply_agent.schemas.envelopes import ToolErrorCode, ToolResponse


def _parse_categories(raw_categories: list[str]) -> tuple[list[SupplyCategory], list[str]]:
    parsed: list[SupplyCategory] = []
    invalid: list[str] = []
    for raw in raw_categories:
        normalized = raw.strip().lower()
        try:
            parsed.append(SupplyCategory(normalized))
        except ValueError:
            invalid.append(raw)
    return parsed, invalid


async def resolve_ngo_location(
    location_query: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Resolves an NGO's delivery address, city, or landmark into GPS coordinates.

    Persists the normalized `GeoPoint` into session state (`ngo_location`) so
    nearby Places checks and Routes Matrix calculations reuse the exact point.

    Args:
        location_query: Human-readable city, district, street address, or landmark
            (e.g., "Whitefield, Bengaluru" or "Guindy, Chennai").

    Returns:
        Standardized tool envelope with formatted address, latitude, longitude,
        city, and region.
    """
    cleaned = location_query.strip()
    if len(cleaned) < 2:
        return ToolResponse.error(
            code=ToolErrorCode.INVALID_INPUT,
            message="location_query must contain at least 2 characters.",
            recovery_hint="Ask the NGO for a valid city, district, or postal code.",
        )

    maps_client = ClientRegistry.get_maps_client()
    with traced_operation(
        "maps.geocode_location",
        attributes={"maps.query_length": len(cleaned)},
    ) as span:
        try:
            point = await maps_client.geocode_location(location_query=cleaned)
        except BackendClientError as exc:
            return ToolResponse.error(
                code=exc.error_code,
                message=str(exc),
                recovery_hint=exc.recovery_hint,
            )

        if point is None:
            span.set_attribute("maps.geocode_hit", False)
            return ToolResponse.not_found(
                message=f"Could not geocode location '{cleaned}'.",
                recovery_hint=(
                    "Retry with a broader city/district name (e.g., 'Bengaluru, Karnataka') "
                    "or ask the NGO coordinator for a nearby landmark or postal code."
                ),
            )

        span.set_attribute("maps.geocode_hit", True)
        span.set_attribute("maps.city", point.city or "")
        tool_context.state[StateKeys.NGO_LOCATION] = serialize_model(point)

        return ToolResponse.ok(
            data={
                "formatted_address": point.formatted_address,
                "latitude": point.latitude,
                "longitude": point.longitude,
                "city": point.city,
                "region": point.region,
                "country_code": point.country_code,
            }
        )


async def discover_nearby_verified_places(
    item_categories: list[str],
    radius_km: float,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Finds operational medical/ration depots near the NGO via Google Maps Places API.

    Cross-checking physical operating status (`businessStatus == OPERATIONAL`)
    protects NGOs from dispatching trucks to temporarily closed warehouses.

    Args:
        item_categories: Canonical supply categories (e.g., `["medical_kit", "ration_pack"]`).
        radius_km: Search radius in kilometers around the resolved `ngo_location` (1 to 500).

    Returns:
        Standardized envelope summarizing operational places found nearby.
    """
    origin = read_model(tool_context.state, StateKeys.NGO_LOCATION, GeoPoint)
    if origin is None:
        return ToolResponse.error(
            code=ToolErrorCode.MISSING_PREREQUISITE_STATE,
            message="NGO location has not been resolved yet.",
            recovery_hint="Call `resolve_ngo_location` before calling `discover_nearby_verified_places`.",
        )

    if not (1.0 <= radius_km <= 500.0):
        return ToolResponse.error(
            code=ToolErrorCode.INVALID_INPUT,
            message=f"radius_km must be between 1 and 500 km, got {radius_km}.",
            recovery_hint="Clamp radius_km to the [1, 500] km range and retry.",
        )

    categories, invalid = _parse_categories(item_categories)
    if not categories:
        return ToolResponse.error(
            code=ToolErrorCode.INVALID_INPUT,
            message=f"No valid supply categories provided. Invalid values: {invalid}.",
            recovery_hint=(
                "Use canonical categories: "
                + ", ".join(c.value for c in SupplyCategory)
            ),
        )

    maps_client = ClientRegistry.get_maps_client()
    with traced_operation(
        "maps.places_nearby",
        attributes={"maps.radius_km": radius_km, "maps.category_count": len(categories)},
    ) as span:
        try:
            places = await maps_client.search_nearby_supply_places(
                origin=origin,
                categories=categories,
                radius_km=radius_km,
            )
        except BackendClientError as exc:
            return ToolResponse.error(
                code=exc.error_code,
                message=str(exc),
                recovery_hint=exc.recovery_hint,
            )

        span.set_attribute("maps.places_count", len(places))
        tool_context.state[StateKeys.TEMP_MAPS_NEARBY_PLACES] = serialize_model_list(
            places
        )

        warnings = (
            [f"Ignored unrecognized categories: {invalid}"] if invalid else []
        )
        return ToolResponse.ok(
            data={
                "origin": origin.formatted_address,
                "radius_km": radius_km,
                "operational_places_found": len(places),
                "places_preview": [
                    {
                        "name": p.name,
                        "business_status": p.business_status,
                        "google_rating": p.google_rating,
                        "matched_vendor_id": p.matched_vendor_id,
                    }
                    for p in places[:8]
                ],
            },
            warnings=warnings,
        )


async def calculate_delivery_logistics(
    vendor_ids: list[str],
    urgency: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Calculates road distance, ETA, and freight cost from shortlisted vendors to the NGO.

    Uses Google Maps Routes API (`computeRouteMatrix`) for the requested vendor IDs
    found in session state (`temp:bq_vendor_candidates`).

    Args:
        vendor_ids: List of BigQuery `vendor_id` strings to route.
        urgency: Delivery urgency (`emergency_24h`, `urgent_72h`, or `standard_7d`).

    Returns:
        Standardized envelope containing per-vendor distance, ETA, and transport cost.
    """
    origin = read_model(tool_context.state, StateKeys.NGO_LOCATION, GeoPoint)
    if origin is None:
        return ToolResponse.error(
            code=ToolErrorCode.MISSING_PREREQUISITE_STATE,
            message="NGO location is missing from session state.",
            recovery_hint="Call `resolve_ngo_location` first.",
        )

    candidates = read_model_list(
        tool_context.state, StateKeys.TEMP_BQ_VENDOR_CANDIDATES, VendorCandidate
    )
    if not candidates:
        return ToolResponse.error(
            code=ToolErrorCode.MISSING_PREREQUISITE_STATE,
            message="No BigQuery vendor candidates found in session state.",
            recovery_hint="Call `query_trusted_vendors` before computing delivery logistics.",
        )

    try:
        urgency_enum = UrgencyLevel(urgency.strip().lower())
    except ValueError:
        urgency_enum = UrgencyLevel.URGENT_72H

    wanted_ids = {v.strip() for v in vendor_ids if v.strip()}
    selected = (
        [c for c in candidates if c.vendor_id in wanted_ids]
        if wanted_ids
        else candidates
    )
    if not selected:
        return ToolResponse.not_found(
            message=f"None of the requested vendor_ids {sorted(wanted_ids)} matched session candidates.",
            recovery_hint="Pass vendor IDs returned by `query_trusted_vendors`.",
        )

    maps_client = ClientRegistry.get_maps_client()
    with traced_operation(
        "maps.compute_route_matrix",
        attributes={"maps.vendor_count": len(selected), "ngo.urgency": urgency_enum.value},
    ) as span:
        try:
            quotes = await maps_client.compute_route_matrix(
                destination=origin,
                vendors=selected,
                urgency=urgency_enum,
            )
        except BackendClientError as exc:
            return ToolResponse.error(
                code=exc.error_code,
                message=str(exc),
                recovery_hint=exc.recovery_hint,
            )

        span.set_attribute("maps.routes_computed", len(quotes))
        tool_context.state[StateKeys.TEMP_MAPS_ROUTE_QUOTES] = serialize_model_list(
            quotes
        )
        return ToolResponse.ok(
            data={
                "destination": origin.formatted_address,
                "urgency": urgency_enum.value,
                "route_quotes": [q.model_dump(mode="json") for q in quotes],
            }
        )

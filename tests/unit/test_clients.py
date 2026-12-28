"""Unit tests for production BigQueryVendorClient and GoogleMapsClient safeguards."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
import respx
from google.api_core import exceptions as api_exceptions
from pydantic import SecretStr

from ngo_supply_agent.clients.bigquery_client import BigQueryVendorClient
from ngo_supply_agent.clients.maps_client import GoogleMapsClient
from ngo_supply_agent.clients.protocols import BackendClientError
from ngo_supply_agent.config import Settings
from ngo_supply_agent.schemas.domain import (
    GeoPoint,
    SupplyCategory,
    UrgencyLevel,
    VendorCandidate,
)
from ngo_supply_agent.schemas.envelopes import ToolErrorCode


class _FakeRow(dict[str, Any]):
    """Mimics google.cloud.bigquery.Row `.items()` interface."""


def _gcp_settings() -> Settings:
    return Settings(
        NGO_DATA_BACKEND="gcp",
        GOOGLE_CLOUD_PROJECT="test-ngo-project",
        NGO_BQ_DATASET="ngo_supply_registry",
        NGO_BQ_MAX_BYTES_BILLED=52_428_800,
        GOOGLE_MAPS_API_KEY=SecretStr("test-maps-key-not-real"),
        NGO_MAPS_MAX_RETRIES=2,
        NGO_ENVIRONMENT="staging",
    )


@pytest.mark.unit
async def test_bigquery_client_uses_parameterized_sql_bytes_cap_and_labels() -> None:
    fake_job = MagicMock()
    fake_job.result.return_value = [
        _FakeRow(
            vendor_id="VND-1",
            vendor_name="Trusted Med Hub",
            latitude=12.95,
            longitude=77.60,
            formatted_address="Bengaluru, IN",
            city="Bengaluru",
            region="Karnataka",
            country_code="IN",
            place_id="place_1",
            trust_score=92.0,
            on_time_delivery_rate=0.96,
            verified_ngo_deliveries=50,
            certifications=["WHO-GMP"],
            is_ngo_empanelled=True,
            is_blacklisted=False,
            cold_chain_capable=True,
            contact_phone=None,
            category="medical_kit",
            sku_name="Primary Trauma Kit",
            unit_price_usd=17.5,
            bulk_threshold_units=100,
            bulk_discount_pct=10.0,
            available_stock_units=500,
            lead_time_hours=12,
        )
    ]
    fake_bq = MagicMock()
    fake_bq.query.return_value = fake_job

    client = BigQueryVendorClient(_gcp_settings(), client=fake_bq)
    vendors = await client.search_trusted_vendors(
        categories=[SupplyCategory.MEDICAL_KIT],
        min_trust_score=80.0,
        required_certifications=["WHO-GMP"],
        region_hint="Bengaluru'; DROP TABLE trusted_vendors;--",
    )

    assert len(vendors) == 1
    assert vendors[0].vendor_id == "VND-1"

    # Verify SQL never interpolates user input and applies bytes cap + FinOps labels
    sql_arg, kwargs = fake_bq.query.call_args.args[0], fake_bq.query.call_args.kwargs
    assert "DROP TABLE" not in sql_arg
    assert "@region_hint" in sql_arg
    job_config = kwargs["job_config"]
    assert job_config.maximum_bytes_billed == 52_428_800
    assert job_config.labels["app"] == "ngo-supply-agent"
    assert job_config.labels["env"] == "staging"


@pytest.mark.unit
async def test_bigquery_client_translates_bytes_exceeded_error() -> None:
    fake_bq = MagicMock()
    fake_bq.query.side_effect = api_exceptions.BadRequest(
        "Query exceeded limit for bytes billed: 52428800. maximumBytesBilled"
    )
    client = BigQueryVendorClient(_gcp_settings(), client=fake_bq)

    with pytest.raises(BackendClientError) as exc_info:
        await client.search_trusted_vendors(
            categories=[SupplyCategory.MEDICAL_KIT], min_trust_score=75.0
        )
    assert exc_info.value.error_code == ToolErrorCode.BIGQUERY_BYTES_EXCEEDED


@pytest.mark.unit
def test_bigquery_client_rejects_malicious_dataset_identifier() -> None:
    bad_settings = Settings(
        NGO_DATA_BACKEND="gcp",
        GOOGLE_CLOUD_PROJECT="test-project",
        NGO_BQ_DATASET="dataset; DROP TABLE x",
    )
    with pytest.raises(ValueError, match="Invalid BigQuery dataset"):
        BigQueryVendorClient(bad_settings)


@pytest.mark.unit
@respx.mock
async def test_maps_client_geocode_places_fieldmask_and_route_retry() -> None:
    respx.get("https://maps.googleapis.com/maps/api/geocode/json").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "OK",
                "results": [
                    {
                        "formatted_address": "Whitefield, Bengaluru, Karnataka, India",
                        "place_id": "pid_wf",
                        "geometry": {"location": {"lat": 12.9698, "lng": 77.75}},
                        "address_components": [
                            {"long_name": "Bengaluru", "types": ["locality"]},
                            {
                                "long_name": "Karnataka",
                                "types": ["administrative_area_level_1"],
                            },
                            {"short_name": "IN", "types": ["country"]},
                        ],
                    }
                ],
            },
        )
    )

    places_route = respx.post("https://places.googleapis.com/v1/places:searchNearby").mock(
        return_value=httpx.Response(
            200,
            json={
                "places": [
                    {
                        "id": "place_abc",
                        "displayName": {"text": "Arogya Depot"},
                        "formattedAddress": "Domlur, Bengaluru",
                        "location": {"latitude": 12.958, "longitude": 77.641},
                        "businessStatus": "OPERATIONAL",
                        "rating": 4.8,
                        "userRatingCount": 140,
                        "primaryType": "pharmacy",
                    }
                ]
            },
        )
    )

    # First attempt returns 429 (rate-limited), second succeeds -> verifies retry logic
    matrix_route = respx.post(
        "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
    ).mock(
        side_effect=[
            httpx.Response(429, json={"error": "rate limit"}),
            httpx.Response(
                200,
                json=[
                    {
                        "originIndex": 0,
                        "destinationIndex": 0,
                        "condition": "ROUTE_EXISTS",
                        "distanceMeters": 14200,
                        "duration": "1800s",
                    }
                ],
            ),
        ]
    )

    async with httpx.AsyncClient() as http_client:
        maps = GoogleMapsClient(_gcp_settings(), http_client=http_client)
        point = await maps.geocode_location(location_query="Whitefield, Bengaluru")
        assert point is not None
        assert point.city == "Bengaluru"
        assert point.region == "Karnataka"

        places = await maps.search_nearby_supply_places(
            origin=point,
            categories=[SupplyCategory.MEDICAL_KIT],
            radius_km=25.0,
        )
        assert len(places) == 1
        assert places[0].business_status == "OPERATIONAL"
        assert "X-Goog-FieldMask" in places_route.calls.last.request.headers

        vendor = VendorCandidate(
            vendor_id="VND-1",
            vendor_name="Arogya Depot",
            location=GeoPoint(
                latitude=12.958, longitude=77.641, formatted_address="Domlur, Bengaluru"
            ),
            trust_score=94.0,
            on_time_delivery_rate=0.97,
        )
        quotes = await maps.compute_route_matrix(
            destination=point,
            vendors=[vendor],
            urgency=UrgencyLevel.EMERGENCY_24H,
        )
        assert matrix_route.call_count == 2
        assert len(quotes) == 1
        assert quotes[0].distance_km == 14.2
        assert quotes[0].duration_minutes == 30.0
        assert quotes[0].route_source == "google_maps_routes_v2"


@pytest.mark.unit
async def test_bigquery_audit_benchmarks_and_timeout_handling() -> None:
    audit_job = MagicMock()
    audit_job.result.return_value = [
        _FakeRow(
            vendor_id="VND-1",
            last_audit_date="2026-10-01",
            audit_status="PASSED",
            defect_rate_pct=0.5,
            avg_ngo_rating=4.8,
            total_audited_orders=100,
            recent_incidents=[],
            certifications=["WHO-GMP"],
        )
    ]
    bench_job = MagicMock()
    bench_job.result.return_value = [
        _FakeRow(
            category="medical_kit",
            region="Karnataka",
            median_unit_price_usd=18.0,
            p25_unit_price_usd=16.5,
            p75_unit_price_usd=20.0,
            sample_size=250,
        )
    ]
    timeout_job = MagicMock()
    timeout_job.result.side_effect = TimeoutError("timed out")

    fake_bq = MagicMock()
    fake_bq.query.side_effect = [audit_job, bench_job, timeout_job]

    client = BigQueryVendorClient(_gcp_settings(), client=fake_bq)
    audit = await client.get_vendor_audit_record(vendor_id="VND-1")
    assert audit is not None
    assert audit.audit_status == "PASSED"

    benchmarks = await client.get_price_benchmarks(
        categories=[SupplyCategory.MEDICAL_KIT], region="Karnataka"
    )
    assert len(benchmarks) == 1
    assert benchmarks[0].median_unit_price_usd == 18.0

    with pytest.raises(BackendClientError) as exc_info:
        await client.get_vendor_audit_record(vendor_id="VND-TIMEOUT")
    assert exc_info.value.error_code == ToolErrorCode.BIGQUERY_TIMEOUT


@pytest.mark.unit
@respx.mock
async def test_maps_client_missing_key_zero_results_and_haversine_fallback() -> None:
    no_key_client = GoogleMapsClient(
        Settings(NGO_DATA_BACKEND="gcp", GOOGLE_MAPS_API_KEY=None)
    )
    with pytest.raises(BackendClientError) as exc_info:
        await no_key_client.geocode_location(location_query="Bengaluru")
    assert exc_info.value.error_code == ToolErrorCode.MAPS_API_ERROR

    respx.get("https://maps.googleapis.com/maps/api/geocode/json").mock(
        return_value=httpx.Response(200, json={"status": "ZERO_RESULTS", "results": []})
    )
    respx.post(
        "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
    ).mock(return_value=httpx.Response(200, json=[]))

    async with httpx.AsyncClient() as http_client:
        maps = GoogleMapsClient(_gcp_settings(), http_client=http_client)
        assert await maps.geocode_location(location_query="Nowhere") is None

        dest = GeoPoint(latitude=12.97, longitude=77.75, formatted_address="Whitefield")
        vendor = VendorCandidate(
            vendor_id="VND-FALLBACK",
            vendor_name="Fallback Depot",
            location=GeoPoint(
                latitude=12.95, longitude=77.64, formatted_address="Domlur"
            ),
            trust_score=90.0,
            on_time_delivery_rate=0.95,
        )
        quotes = await maps.compute_route_matrix(
            destination=dest,
            vendors=[vendor],
            urgency=UrgencyLevel.STANDARD_7D,
        )
        assert len(quotes) == 1
        assert quotes[0].route_source == "haversine_fallback"
        assert quotes[0].distance_km > 0.0

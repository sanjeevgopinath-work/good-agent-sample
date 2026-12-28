"""Unit tests for BigQuery, Google Maps, and NGO profile ADK tools."""

from __future__ import annotations

from typing import Any

import pytest

from ngo_supply_agent.context.state import StateKeys
from ngo_supply_agent.tools.bigquery_tools import (
    get_vendor_trust_and_price_audit,
    query_trusted_vendors,
)
from ngo_supply_agent.tools.maps_tools import (
    calculate_delivery_logistics,
    discover_nearby_verified_places,
    resolve_ngo_location,
)
from ngo_supply_agent.tools.profile_tools import (
    get_ngo_procurement_preferences,
    save_ngo_procurement_preferences,
)


@pytest.mark.unit
async def test_maps_tools_lifecycle_and_validation(tool_context: Any) -> None:
    # Missing prerequisite state gives structured recovery hint
    pre_resp = await discover_nearby_verified_places(
        item_categories=["medical_kit"], radius_km=30.0, tool_context=tool_context
    )
    assert pre_resp["status"] == "error"
    assert pre_resp["error_code"] == "missing_prerequisite_state"

    # Invalid short query rejected cleanly
    bad_geo = await resolve_ngo_location(location_query="x", tool_context=tool_context)
    assert bad_geo["status"] == "error"
    assert bad_geo["error_code"] == "invalid_input"

    # Unknown location returns not_found with recovery hint
    miss = await resolve_ngo_location(
        location_query="unknown_nowhere_planet", tool_context=tool_context
    )
    assert miss["status"] == "not_found"
    assert "recovery_hint" in miss

    # Valid geocode writes normalized GeoPoint to session state
    ok_geo = await resolve_ngo_location(
        location_query="Koramangala, Bengaluru", tool_context=tool_context
    )
    assert ok_geo["status"] == "ok"
    assert ok_geo["data"]["city"] == "Bengaluru"
    assert StateKeys.NGO_LOCATION in tool_context.state

    # Out-of-bounds radius rejected
    bad_rad = await discover_nearby_verified_places(
        item_categories=["medical_kit"], radius_km=999.0, tool_context=tool_context
    )
    assert bad_rad["status"] == "error"

    # Valid nearby places check stores results in temp:* state
    places_resp = await discover_nearby_verified_places(
        item_categories=["medical_kit", "ration_pack"],
        radius_km=40.0,
        tool_context=tool_context,
    )
    assert places_resp["status"] == "ok"
    assert places_resp["data"]["operational_places_found"] >= 3
    assert StateKeys.TEMP_MAPS_NEARBY_PLACES in tool_context.state


@pytest.mark.unit
async def test_bigquery_tools_and_route_matrix_join(tool_context: Any) -> None:
    # Invalid category rejected cleanly
    bad_cat = await query_trusted_vendors(
        item_categories=["spaceships"],
        min_trust_score=80.0,
        tool_context=tool_context,
    )
    assert bad_cat["status"] == "error"
    assert bad_cat["error_code"] == "invalid_input"

    # Valid BigQuery lookup populates temp state and excludes blacklisted vendor
    bq_resp = await query_trusted_vendors(
        item_categories=["medical_kit", "ration_pack"],
        min_trust_score=75.0,
        region_hint="Karnataka",
        tool_context=tool_context,
    )
    assert bq_resp["status"] == "ok"
    assert bq_resp["data"]["candidate_count"] >= 3
    previews = bq_resp["data"]["vendors_preview"]
    assert all(v["vendor_id"] != "VND-BLR-999" for v in previews)
    assert StateKeys.TEMP_BQ_VENDOR_CANDIDATES in tool_context.state
    assert StateKeys.TEMP_BQ_PRICE_BENCHMARKS in tool_context.state

    # Audit lookup for known & unknown vendor
    audit_ok = await get_vendor_trust_and_price_audit(
        vendor_id="VND-BLR-004", item_category="medical_kit", tool_context=tool_context
    )
    assert audit_ok["status"] == "ok"
    assert audit_ok["data"]["audit"]["audit_status"] == "CONDITIONAL_REVIEW"
    assert len(audit_ok["data"]["audit"]["recent_incidents"]) >= 1

    audit_miss = await get_vendor_trust_and_price_audit(
        vendor_id="VND-DOES-NOT-EXIST", tool_context=tool_context
    )
    assert audit_miss["status"] == "not_found"

    # Resolve location and calculate logistics for top 2 vendors
    await resolve_ngo_location(location_query="Bengaluru", tool_context=tool_context)
    route_resp = await calculate_delivery_logistics(
        vendor_ids=["VND-BLR-001", "VND-BLR-003"],
        urgency="emergency_24h",
        tool_context=tool_context,
    )
    assert route_resp["status"] == "ok"
    assert len(route_resp["data"]["route_quotes"]) == 2
    assert StateKeys.TEMP_MAPS_ROUTE_QUOTES in tool_context.state


@pytest.mark.unit
async def test_ngo_profile_tools_persist_user_state_and_mark_memory_dirty(
    tool_context: Any,
) -> None:
    empty = await get_ngo_procurement_preferences(tool_context=tool_context)
    assert empty["status"] == "not_found"

    saved = await save_ngo_procurement_preferences(
        ngo_name="Seva Field Relief",
        default_location="Whitefield, Bengaluru",
        min_trust_score=85.0,
        required_certifications=["who-gmp", "fssai"],
        default_priority="highest_trust",
        tool_context=tool_context,
    )
    assert saved["status"] == "ok"
    assert saved["data"]["saved_profile"]["required_certifications"] == ["FSSAI", "WHO-GMP"]
    assert tool_context.state[StateKeys.TEMP_MEMORY_DIRTY] is True

    loaded = await get_ngo_procurement_preferences(tool_context=tool_context)
    assert loaded["status"] == "ok"
    assert loaded["data"]["profile"]["ngo_name"] == "Seva Field Relief"
    assert loaded["data"]["profile"]["min_trust_score"] == 85.0

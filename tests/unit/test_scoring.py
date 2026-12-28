"""Unit tests for the deterministic landed-cost, trust, anomaly, and split-order engine."""

from __future__ import annotations

import pytest

from ngo_supply_agent.clients.mock_clients import (
    MockBigQueryVendorClient,
    MockGoogleMapsClient,
)
from ngo_supply_agent.domain.scoring import evaluate_procurement_candidates
from ngo_supply_agent.schemas.domain import (
    PriorityPreset,
    SupplyCategory,
    SupplyItemRequest,
    SupplyRequirement,
    UrgencyLevel,
)


@pytest.mark.unit
async def test_balanced_ranking_computes_exact_bulk_discounts_and_landed_cost() -> None:
    catalog = MockBigQueryVendorClient()
    maps = MockGoogleMapsClient()

    ngo_loc = await maps.geocode_location(location_query="Whitefield, Bengaluru")
    assert ngo_loc is not None

    req = SupplyRequirement(
        ngo_name="Asha Relief",
        delivery_location="Whitefield, Bengaluru",
        items=[
            SupplyItemRequest(category=SupplyCategory.MEDICAL_KIT, quantity=150),
            SupplyItemRequest(category=SupplyCategory.RATION_PACK, quantity=250),
        ],
        max_distance_km=50.0,
        min_trust_score=75.0,
        urgency=UrgencyLevel.URGENT_72H,
        priority_preset=PriorityPreset.BALANCED,
    )

    vendors = await catalog.search_trusted_vendors(
        categories=[SupplyCategory.MEDICAL_KIT, SupplyCategory.RATION_PACK],
        min_trust_score=75.0,
        region_hint="Karnataka",
    )
    routes = await maps.compute_route_matrix(
        destination=ngo_loc, vendors=vendors, urgency=req.urgency
    )
    places = await maps.search_nearby_supply_places(
        origin=ngo_loc,
        categories=[SupplyCategory.MEDICAL_KIT, SupplyCategory.RATION_PACK],
        radius_km=50.0,
    )
    benchmarks = await catalog.get_price_benchmarks(
        categories=[SupplyCategory.MEDICAL_KIT, SupplyCategory.RATION_PACK],
        region="Karnataka",
    )

    result = evaluate_procurement_candidates(
        requirement=req,
        ngo_location=ngo_loc,
        candidates=vendors,
        routes=routes,
        nearby_places=places,
        benchmarks=benchmarks,
    )

    assert result.eligible_candidates >= 3
    # Blacklisted vendor VND-BLR-999 must never appear
    assert all(v.vendor_id != "VND-BLR-999" for v in result.ranked_vendors)

    # Full-basket high-trust co-op should rank #1 ahead of suspicious discounter
    top = result.ranked_vendors[0]
    assert top.vendor_id == "VND-BLR-001"
    assert top.maps_verified_operational is True
    assert top.bulk_savings_usd > 0.0
    # Verify exact arithmetic: 150 * 18.50 * 0.88 + 250 * 11.20 * 0.90 = 2442.0 + 2520.0 = 4962.0
    assert top.items_subtotal_usd == pytest.approx(4962.0, abs=0.05)
    assert top.total_landed_cost_usd == pytest.approx(
        top.items_subtotal_usd + top.transport_cost_usd, abs=0.01
    )

    # Suspiciously cheap vendor VND-BLR-004 must carry PRICE_ANOMALY_REVIEW warning
    discounter = next(v for v in result.ranked_vendors if v.vendor_id == "VND-BLR-004")
    flag_codes = {f.code for f in discounter.flags}
    assert "PRICE_ANOMALY_REVIEW" in flag_codes

    # Split-order plan should combine lowest-cost trusted specialists (Sahyadri + Deccan)
    # and exclude the unempanelled anomalous discounter!
    assert len(result.split_order_plan) == 2
    split_ids = {a.category: a.vendor_id for a in result.split_order_plan}
    assert split_ids[SupplyCategory.MEDICAL_KIT] == "VND-BLR-003"
    assert split_ids[SupplyCategory.RATION_PACK] == "VND-BLR-002"
    assert result.split_order_total_usd is not None
    assert result.split_order_total_usd < top.total_landed_cost_usd


@pytest.mark.unit
async def test_certification_and_cold_chain_guardrails() -> None:
    catalog = MockBigQueryVendorClient()
    maps = MockGoogleMapsClient()
    ngo_loc = await maps.geocode_location(location_query="Bengaluru")
    assert ngo_loc is not None

    req = SupplyRequirement(
        delivery_location="Bengaluru",
        items=[
            SupplyItemRequest(
                category=SupplyCategory.MEDICAL_KIT,
                quantity=100,
                specifications="Requires cold-chain insulin storage",
            ),
        ],
        required_certifications=["WHO-GMP"],
        total_budget_usd=1000.0,  # Intentionally tight to exercise OVER_TOTAL_BUDGET
        priority_preset=PriorityPreset.HIGHEST_TRUST,
    )

    vendors = await catalog.search_trusted_vendors(
        categories=[SupplyCategory.MEDICAL_KIT],
        min_trust_score=75.0,
        region_hint="Karnataka",
    )
    routes = await maps.compute_route_matrix(
        destination=ngo_loc, vendors=vendors, urgency=req.urgency
    )

    result = evaluate_procurement_candidates(
        requirement=req,
        ngo_location=ngo_loc,
        candidates=vendors,
        routes=routes,
    )

    # VND-BLR-004 lacks WHO-GMP and must be excluded completely
    ids = [v.vendor_id for v in result.ranked_vendors]
    assert "VND-BLR-004" not in ids
    assert "VND-BLR-001" in ids
    assert "VND-BLR-003" in ids

    # Tight budget triggers OVER_TOTAL_BUDGET flag cleanly
    assert result.ranked_vendors[0].within_budget is False
    assert any(f.code == "OVER_TOTAL_BUDGET" for f in result.ranked_vendors[0].flags)


@pytest.mark.unit
async def test_zero_eligible_vendors_returns_clear_global_warning() -> None:
    catalog = MockBigQueryVendorClient()
    maps = MockGoogleMapsClient()
    ngo_loc = await maps.geocode_location(location_query="Bengaluru")
    assert ngo_loc is not None

    req = SupplyRequirement(
        delivery_location="Bengaluru",
        items=[SupplyItemRequest(category=SupplyCategory.MEDICAL_KIT, quantity=50)],
        required_certifications=["NON_EXISTENT_CERT_XYZ"],
    )
    vendors = await catalog.search_trusted_vendors(
        categories=[SupplyCategory.MEDICAL_KIT],
        min_trust_score=75.0,
    )
    routes = await maps.compute_route_matrix(
        destination=ngo_loc, vendors=vendors, urgency=req.urgency
    )

    result = evaluate_procurement_candidates(
        requirement=req,
        ngo_location=ngo_loc,
        candidates=vendors,
        routes=routes,
    )
    assert result.eligible_candidates == 0
    assert result.ranked_vendors == []
    assert len(result.global_warnings) == 1

"""Deterministic landed-cost, trust-scoring, compliance, and split-order engine.

Separating multi-criteria math and policy checks into pure Python functions
guarantees:
- Exact landed cost arithmetic (bulk discounts + freight) with zero LLM math drift.
- Reproducible rankings for auditability and ADK trajectory evaluation.
- Hard policy guardrails (blacklist exclusion, certification checks, counterfeit
  price-anomaly warnings).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ngo_supply_agent.schemas.domain import (
    ComplianceFlag,
    GeoPoint,
    NearbyPlaceVerification,
    PriceBenchmark,
    PriorityPreset,
    ProcurementEvaluation,
    RouteQuote,
    ScoredVendor,
    SplitOrderAllocation,
    SupplyCategory,
    SupplyRequirement,
    UrgencyLevel,
    VendorCandidate,
)


@dataclass(frozen=True)
class _PreliminaryCandidate:
    vendor: VendorCandidate
    route: RouteQuote
    covered: list[SupplyCategory]
    missing: list[SupplyCategory]
    items_subtotal: float
    bulk_savings: float
    landed_cost: float
    within_budget: bool
    maps_verified: bool
    flags: list[ComplianceFlag]

PRESET_WEIGHTS: dict[PriorityPreset, dict[str, float]] = {
    PriorityPreset.BALANCED: {
        "cost": 0.35,
        "trust": 0.35,
        "proximity": 0.20,
        "coverage": 0.10,
    },
    PriorityPreset.LOWEST_COST: {
        "cost": 0.55,
        "trust": 0.25,
        "proximity": 0.10,
        "coverage": 0.10,
    },
    PriorityPreset.HIGHEST_TRUST: {
        "cost": 0.20,
        "trust": 0.55,
        "proximity": 0.15,
        "coverage": 0.10,
    },
    PriorityPreset.FASTEST_DELIVERY: {
        "cost": 0.20,
        "trust": 0.25,
        "proximity": 0.45,
        "coverage": 0.10,
    },
}

_URGENCY_MAX_LEAD_HOURS: dict[UrgencyLevel, int] = {
    UrgencyLevel.EMERGENCY_24H: 24,
    UrgencyLevel.URGENT_72H: 72,
    UrgencyLevel.STANDARD_7D: 168,
}


def _effective_unit_price(
    unit_price_usd: float,
    quantity: int,
    bulk_threshold: int,
    bulk_discount_pct: float,
) -> tuple[float, float]:
    """Returns `(effective_unit_price, total_bulk_savings)` for a line item."""
    if quantity >= bulk_threshold and bulk_discount_pct > 0.0:
        discounted = unit_price_usd * (1.0 - bulk_discount_pct / 100.0)
        savings = (unit_price_usd - discounted) * quantity
        return round(discounted, 4), round(savings, 2)
    return unit_price_usd, 0.0


def _build_split_order_plan(
    *,
    requirement: SupplyRequirement,
    eligible_vendors: Sequence[VendorCandidate],
    routes_by_vendor: dict[str, RouteQuote],
    benchmarks_by_cat: dict[SupplyCategory, PriceBenchmark],
    anomaly_threshold_pct: float,
) -> tuple[list[SplitOrderAllocation], float | None]:
    """Computes a greedy category-level split order across trusted nearby vendors."""
    allocations: list[SplitOrderAllocation] = []
    for item_req in requirement.items:
        best_choice: tuple[float, SplitOrderAllocation] | None = None
        for vendor in eligible_vendors:
            route = routes_by_vendor.get(vendor.vendor_id)
            if route is None or route.distance_km > requirement.max_distance_km:
                continue
            catalog_match = next(
                (c for c in vendor.catalog_items if c.category == item_req.category),
                None,
            )
            if catalog_match is None or catalog_match.available_stock_units < item_req.quantity:
                continue

            eff_unit, _ = _effective_unit_price(
                catalog_match.unit_price_usd,
                item_req.quantity,
                catalog_match.bulk_threshold_units,
                catalog_match.bulk_discount_pct,
            )
            # Exclude suspicious counterfeit-level underpricing from auto split-order plan
            benchmark = benchmarks_by_cat.get(item_req.category)
            if benchmark is not None:
                discount_vs_median = (
                    (benchmark.median_unit_price_usd - eff_unit)
                    / benchmark.median_unit_price_usd
                    * 100.0
                )
                if discount_vs_median >= anomaly_threshold_pct and not vendor.is_ngo_empanelled:
                    continue

            line_cost = round(eff_unit * item_req.quantity + route.estimated_transport_cost_usd, 2)
            # Tie-break slightly in favor of higher trust
            objective = line_cost * (1.0 + (100.0 - vendor.trust_score) * 0.002)
            alloc = SplitOrderAllocation(
                category=item_req.category,
                quantity=item_req.quantity,
                vendor_id=vendor.vendor_id,
                vendor_name=vendor.vendor_name,
                unit_price_usd=round(eff_unit, 2),
                line_landed_cost_usd=line_cost,
                distance_km=route.distance_km,
                trust_score=vendor.trust_score,
            )
            if best_choice is None or objective < best_choice[0]:
                best_choice = (objective, alloc)

        if best_choice is not None:
            allocations.append(best_choice[1])

    if not allocations:
        return [], None
    total = round(sum(a.line_landed_cost_usd for a in allocations), 2)
    return allocations, total


def evaluate_procurement_candidates(
    *,
    requirement: SupplyRequirement,
    ngo_location: GeoPoint,
    candidates: Sequence[VendorCandidate],
    routes: Sequence[RouteQuote],
    nearby_places: Sequence[NearbyPlaceVerification] = (),
    benchmarks: Sequence[PriceBenchmark] = (),
    price_anomaly_discount_threshold_pct: float = 35.0,
) -> ProcurementEvaluation:
    """Scores, audits, and ranks candidate vendors deterministically."""
    weights = PRESET_WEIGHTS[requirement.priority_preset]
    routes_by_vendor = {r.vendor_id: r for r in routes}
    benchmarks_by_cat = {b.category: b for b in benchmarks}
    verified_place_ids = {
        p.place_id
        for p in nearby_places
        if p.business_status.upper() == "OPERATIONAL" and p.place_id
    }
    verified_vendor_ids = {
        p.matched_vendor_id
        for p in nearby_places
        if p.business_status.upper() == "OPERATIONAL" and p.matched_vendor_id
    }

    req_certs = set(requirement.required_certifications)
    max_lead_hours = _URGENCY_MAX_LEAD_HOURS[requirement.urgency]
    global_warnings: list[str] = []

    preliminary: list[_PreliminaryCandidate] = []
    eligible_vendors: list[VendorCandidate] = []

    for vendor in candidates:
        if vendor.is_blacklisted:
            continue
        if vendor.trust_score < requirement.min_trust_score:
            continue

        route = routes_by_vendor.get(vendor.vendor_id)
        if route is None:
            global_warnings.append(
                f"Skipped {vendor.vendor_name} ({vendor.vendor_id}): missing route calculation."
            )
            continue
        if route.distance_km > requirement.max_distance_km:
            continue

        flags: list[ComplianceFlag] = []
        vendor_certs = {c.upper() for c in vendor.certifications}
        missing_certs = sorted(req_certs - vendor_certs)
        if missing_certs:
            flags.append(
                ComplianceFlag(
                    severity="blocker",
                    code="MISSING_CERTIFICATION",
                    message=f"Missing required certifications: {', '.join(missing_certs)}.",
                )
            )
            continue

        eligible_vendors.append(vendor)

        catalog_by_cat = {item.category: item for item in vendor.catalog_items}
        covered: list[SupplyCategory] = []
        missing: list[SupplyCategory] = []
        subtotal = 0.0
        total_savings = 0.0

        for item_req in requirement.items:
            cat_item = catalog_by_cat.get(item_req.category)
            if cat_item is None:
                missing.append(item_req.category)
                continue

            if cat_item.available_stock_units < item_req.quantity:
                flags.append(
                    ComplianceFlag(
                        severity="warning",
                        code="INSUFFICIENT_STOCK",
                        message=(
                            f"Only {cat_item.available_stock_units} units of "
                            f"{item_req.category.value} in stock (requested {item_req.quantity})."
                        ),
                    )
                )
                missing.append(item_req.category)
                continue

            covered.append(item_req.category)
            eff_unit, savings = _effective_unit_price(
                cat_item.unit_price_usd,
                item_req.quantity,
                cat_item.bulk_threshold_units,
                cat_item.bulk_discount_pct,
            )
            subtotal += eff_unit * item_req.quantity
            total_savings += savings

            if (
                item_req.max_unit_price_usd is not None
                and eff_unit > item_req.max_unit_price_usd
            ):
                flags.append(
                    ComplianceFlag(
                        severity="warning",
                        code="UNIT_PRICE_OVER_CEILING",
                        message=(
                            f"{item_req.category.value} effective unit price ${eff_unit:.2f} "
                            f"exceeds cap ${item_req.max_unit_price_usd:.2f}."
                        ),
                    )
                )

            if cat_item.lead_time_hours > max_lead_hours:
                flags.append(
                    ComplianceFlag(
                        severity="warning",
                        code="LEAD_TIME_SLA_RISK",
                        message=(
                            f"{item_req.category.value} lead time ({cat_item.lead_time_hours}h) "
                            f"exceeds {requirement.urgency.value} target ({max_lead_hours}h)."
                        ),
                    )
                )

            if (
                item_req.specifications
                and "cold" in item_req.specifications.lower()
                and not vendor.cold_chain_capable
            ):
                flags.append(
                    ComplianceFlag(
                        severity="warning",
                        code="NO_COLD_CHAIN",
                        message="Requested cold-chain handling, but vendor lacks verified cold-chain.",
                    )
                )

            # Counterfeit / quality-risk check for suspiciously low pricing
            benchmark = benchmarks_by_cat.get(item_req.category)
            if benchmark is not None:
                discount_vs_median = (
                    (benchmark.median_unit_price_usd - eff_unit)
                    / benchmark.median_unit_price_usd
                    * 100.0
                )
                if discount_vs_median >= price_anomaly_discount_threshold_pct:
                    flags.append(
                        ComplianceFlag(
                            severity="warning",
                            code="PRICE_ANOMALY_REVIEW",
                            message=(
                                f"{item_req.category.value} priced {discount_vs_median:.1f}% "
                                f"below regional median (${benchmark.median_unit_price_usd:.2f}); "
                                "verify batch expiry & authenticity before purchase."
                            ),
                        )
                    )

        if not covered:
            continue

        if not vendor.is_ngo_empanelled:
            flags.append(
                ComplianceFlag(
                    severity="info",
                    code="NOT_NGO_EMPANELLED",
                    message="Vendor is not yet formally NGO-empanelled; request sample invoice & GST/tax ID.",
                )
            )

        items_subtotal = round(subtotal, 2)
        landed_cost = round(items_subtotal + route.estimated_transport_cost_usd, 2)
        within_budget = (
            requirement.total_budget_usd is None
            or landed_cost <= requirement.total_budget_usd
        )
        if not within_budget and requirement.total_budget_usd is not None:
            flags.append(
                ComplianceFlag(
                    severity="warning",
                    code="OVER_TOTAL_BUDGET",
                    message=(
                        f"Total landed cost ${landed_cost:,.2f} exceeds NGO budget "
                        f"${requirement.total_budget_usd:,.2f}."
                    ),
                )
            )

        maps_verified = (
            vendor.vendor_id in verified_vendor_ids
            or (vendor.location.place_id in verified_place_ids)
        )
        preliminary.append(
            _PreliminaryCandidate(
                vendor=vendor,
                route=route,
                covered=covered,
                missing=missing,
                items_subtotal=items_subtotal,
                bulk_savings=round(total_savings, 2),
                landed_cost=landed_cost,
                within_budget=within_budget,
                maps_verified=maps_verified,
                flags=flags,
            )
        )

    if not preliminary:
        global_warnings.append(
            "No vendors satisfied all trust, certification, stock, and distance constraints. "
            "Consider widening max_distance_km or reviewing required certifications."
        )
        return ProcurementEvaluation(
            ngo_location=ngo_location,
            priority_preset=requirement.priority_preset,
            weights_applied=weights,
            total_candidates_evaluated=len(candidates),
            eligible_candidates=0,
            ranked_vendors=[],
            global_warnings=global_warnings,
        )

    # Normalize landed cost across comparable per-covered-item average so partial vendors
    # don't artificially look "cheaper" than full-basket vendors.
    normalized_costs: list[float] = []
    for entry in preliminary:
        covered_units = sum(
            req.quantity for req in requirement.items if req.category in entry.covered
        )
        normalized_costs.append(entry.landed_cost / max(covered_units, 1))

    min_norm_cost = min(normalized_costs)
    max_norm_cost = max(normalized_costs)
    cost_span = max(max_norm_cost - min_norm_cost, 1e-6)

    scored_unsorted: list[ScoredVendor] = []
    for entry, norm_cost in zip(preliminary, normalized_costs, strict=True):
        vendor = entry.vendor
        route = entry.route

        # Cost score: 100 for lowest normalized landed cost, scaling cleanly down to 40
        if len(preliminary) == 1 or max_norm_cost == min_norm_cost:
            cost_score = 95.0
        else:
            cost_score = round(100.0 - 60.0 * ((norm_cost - min_norm_cost) / cost_span), 2)

        # Proximity score: linear decay against max_distance_km
        proximity_score = round(
            max(0.0, 100.0 * (1.0 - route.distance_km / max(requirement.max_distance_km, 1.0))),
            2,
        )

        # Reliability/trust blends BigQuery trust_score (70%), on-time SLA (25%), Maps verification (5%)
        maps_bonus = 5.0 if entry.maps_verified else 0.0
        reliability_score = round(
            min(
                100.0,
                0.70 * vendor.trust_score
                + 25.0 * vendor.on_time_delivery_rate
                + maps_bonus,
            ),
            2,
        )

        coverage_score = round(100.0 * len(entry.covered) / len(requirement.items), 2)

        # Apply small risk penalty for severe warnings (e.g., price anomaly, SLA risk)
        warning_penalty = 0.0
        for flag in entry.flags:
            if flag.code == "PRICE_ANOMALY_REVIEW":
                warning_penalty += 12.0
            elif flag.severity == "warning":
                warning_penalty += 4.0

        composite = round(
            max(
                0.0,
                weights["cost"] * cost_score
                + weights["trust"] * reliability_score
                + weights["proximity"] * proximity_score
                + weights["coverage"] * coverage_score
                - warning_penalty,
            ),
            2,
        )

        scored_unsorted.append(
            ScoredVendor(
                rank=1,  # Assigned after sorting
                vendor_id=vendor.vendor_id,
                vendor_name=vendor.vendor_name,
                address=vendor.location.formatted_address,
                distance_km=route.distance_km,
                eta_minutes=route.duration_minutes,
                covered_categories=entry.covered,
                missing_categories=entry.missing,
                items_subtotal_usd=entry.items_subtotal,
                bulk_savings_usd=entry.bulk_savings,
                transport_cost_usd=route.estimated_transport_cost_usd,
                total_landed_cost_usd=entry.landed_cost,
                trust_score=vendor.trust_score,
                on_time_delivery_rate=vendor.on_time_delivery_rate,
                certifications=vendor.certifications,
                maps_verified_operational=entry.maps_verified,
                cost_score=cost_score,
                proximity_score=proximity_score,
                reliability_score=reliability_score,
                composite_score=composite,
                within_budget=entry.within_budget,
                flags=entry.flags,
            )
        )

    scored_unsorted.sort(
        key=lambda v: (
            -len(v.covered_categories),
            -v.composite_score,
            v.total_landed_cost_usd,
        )
    )
    ranked = [
        vendor.model_copy(update={"rank": idx + 1})
        for idx, vendor in enumerate(scored_unsorted)
    ]

    split_plan: list[SplitOrderAllocation] = []
    split_total: float | None = None
    if len(requirement.items) > 1:
        split_plan, split_total = _build_split_order_plan(
            requirement=requirement,
            eligible_vendors=eligible_vendors,
            routes_by_vendor=routes_by_vendor,
            benchmarks_by_cat=benchmarks_by_cat,
            anomaly_threshold_pct=price_anomaly_discount_threshold_pct,
        )

    return ProcurementEvaluation(
        ngo_location=ngo_location,
        priority_preset=requirement.priority_preset,
        weights_applied=weights,
        total_candidates_evaluated=len(candidates),
        eligible_candidates=len(ranked),
        ranked_vendors=ranked,
        split_order_plan=split_plan,
        split_order_total_usd=split_total,
        global_warnings=global_warnings,
    )

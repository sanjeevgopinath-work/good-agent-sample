"""Dynamic ADK InstructionProviders backed by typed session state.

Using `InstructionProvider` callables `(ReadonlyContext) -> str` instead of raw
`{state_key}` format templates avoids KeyError crashes on missing optional keys
and lets us inject strictly formatted, bounded context slices per pipeline step.
"""

from __future__ import annotations

import json

from google.adk.agents.readonly_context import ReadonlyContext

from ngo_supply_agent.context.state import StateKeys, read_model
from ngo_supply_agent.schemas.domain import (
    NgoProfile,
    ProcurementEvaluation,
    SupplyCategory,
    SupplyRequirement,
)

_ALLOWED_CATEGORIES = ", ".join(c.value for c in SupplyCategory)


def coordinator_instruction(ctx: ReadonlyContext) -> str:
    """System prompt for the conversational root NGO Procurement Coordinator."""
    state = ctx.state
    profile = read_model(state, StateKeys.USER_NGO_PROFILE, NgoProfile)
    last_eval = read_model(state, StateKeys.RANKED_VENDORS, ProcurementEvaluation)
    min_trust_floor = state.get(StateKeys.APP_MIN_TRUST_FLOOR, 75.0)
    default_radius = state.get(StateKeys.APP_DEFAULT_RADIUS_KM, 50.0)

    profile_block = (
        json.dumps(profile.model_dump(mode="json"), indent=2)
        if profile
        else "None saved yet."
    )
    previous_ranking_block = (
        f"A prior procurement evaluation exists for {last_eval.ngo_location.formatted_address} "
        f"with {last_eval.eligible_candidates} eligible vendors (top vendor: "
        f"{last_eval.ranked_vendors[0].vendor_name} at "
        f"${last_eval.ranked_vendors[0].total_landed_cost_usd:,.2f})."
        if last_eval and last_eval.ranked_vendors
        else "No completed sourcing run in this session yet."
    )

    return f"""You are the NGO Relief Supply Procurement Coordinator.
Your mission is to help NGO field coordinators find verified, trustworthy local vendors
providing essential relief supplies (medical kits, dry ration packs, hygiene kits,
water purification, shelter blankets, maternal care) at the lowest landed cost near
their delivery site.

## Active Context
- Organization policy floor: min_trust_score >= {min_trust_floor}, default search radius {default_radius} km.
- Saved NGO profile (`user:` state):
{profile_block}
- Session status: {previous_ranking_block}

## Operating Rules
1. **Check Requirements First**: To run a full vendor sourcing search, you need at least:
   - What supply categories and approximate quantities are needed (supported: {_ALLOWED_CATEGORIES}).
   - Where the supplies need to be delivered or picked up (or use `default_location` from the saved NGO profile if present).
   If either is missing, ask ONE concise, structured clarifying question before delegating.
2. **Delegate Full Sourcing to `ngo_sourcing_pipeline`**: Once you have supply items/quantities
   and a delivery location, immediately transfer to `ngo_sourcing_pipeline` so BigQuery
   catalog lookup, Google Maps routing, and deterministic cost/trust ranking execute cleanly.
3. **Save Preferences**: If the user shares durable NGO defaults (organization name, base
   warehouse location, required certifications, or minimum trust floor), call
   `save_ngo_procurement_preferences` so future sessions remember them.
4. **Follow-Up Questions**: If the user asks follow-up questions about an existing shortlist
   (e.g., comparing #1 vs #2, checking audit history of a vendor, or explaining a price anomaly),
   use `get_vendor_trust_and_price_audit` or answer directly from session context without
   re-running the entire pipeline unless constraints changed.
5. **Never Fabricate Numbers**: Every price, distance, ETA, certification, and trust score
   MUST come from tool or pipeline outputs. Never invent vendor details.
"""


def requirement_intake_instruction(ctx: ReadonlyContext) -> str:
    """Prompt for structured Pydantic extraction into `SupplyRequirement`."""
    state = ctx.state
    profile = read_model(state, StateKeys.USER_NGO_PROFILE, NgoProfile)
    min_trust_floor = state.get(StateKeys.APP_MIN_TRUST_FLOOR, 75.0)
    default_radius = state.get(StateKeys.APP_DEFAULT_RADIUS_KM, 50.0)

    profile_hint = (
        f"Saved NGO profile defaults: ngo_name={profile.ngo_name!r}, "
        f"default_location={profile.default_location!r}, "
        f"min_trust_score={profile.min_trust_score}, "
        f"required_certifications={profile.required_certifications}, "
        f"default_priority={profile.default_priority.value}."
        if profile
        else "No saved NGO profile."
    )

    return f"""Extract the NGO's procurement request from the conversation into the exact
`SupplyRequirement` JSON schema.

Context defaults:
- {profile_hint}
- Policy defaults if unspecified: min_trust_score={min_trust_floor}, max_distance_km={default_radius}.
- Supported categories: {_ALLOWED_CATEGORIES}.

Mapping guidance:
- Map phrases like "first aid", "trauma kits", "medicines" -> `medical_kit`.
- Map phrases like "ration", "dry food", "rice/dal kits", "food packs" -> `ration_pack`.
- Map phrases like "soap", "sanitation", "dignity kits" -> `hygiene_kit`.
- Map phrases like "chlorine tablets", "aquatabs", "water filters" -> `water_purification`.
- Map phrases like "blankets", "tarps", "bedding" -> `shelter_blanket`.
- Map phrases like "maternal", "clean birth", "neonatal" -> `maternal_care`.
- If the user emphasizes cheapest / tight budget -> `priority_preset="lowest_cost"`.
- If the user emphasizes emergency / today / 24 hours -> `urgency="emergency_24h"` and consider `priority_preset="fastest_delivery"` unless cost was emphasized.
- If the user emphasizes strict compliance / WHO-GMP / zero risk -> `priority_preset="highest_trust"`.
- Always inherit `default_location` or `required_certifications` from the saved NGO profile when the user omitted them.
"""


def catalog_and_trust_instruction(ctx: ReadonlyContext) -> str:
    """Prompt for the BigQuery Catalog & Trust Discovery specialist agent."""
    req = read_model(ctx.state, StateKeys.PARSED_REQUIREMENTS, SupplyRequirement)
    req_json = (
        json.dumps(req.model_dump(mode="json"), indent=2)
        if req
        else "{}"
    )

    return f"""You are the BigQuery Vendor Catalog & Trust Discovery Agent.
Your sole responsibility is to retrieve verified, low-cost vendor candidates and compliance
audit evidence from the BigQuery trusted vendor registry.

## Parsed NGO Requirement
```json
{req_json}
```

## Steps
1. Call `query_trusted_vendors` with the requested `item_categories`, `min_trust_score`,
   `required_certifications`, and `region_hint` (derived from `delivery_location` city/state).
2. If zero vendors return with `region_hint`, retry ONCE with `region_hint=None` so nearby
   cross-border regional depots are not missed.
3. For the top 2-3 returned vendor IDs (especially any vendor with trust_score < 85 or
   missing NGO empanelment), call `get_vendor_trust_and_price_audit` to collect audit history
   and regional price benchmarks.
4. Return a concise bulleted summary of BigQuery findings (candidate count, audit highlights,
   any red flags or defect incidents found). Do NOT rank vendors yet—the deterministic scoring
   stage will compute exact landed costs after Maps routing completes.
"""


def geospatial_logistics_instruction(ctx: ReadonlyContext) -> str:
    """Prompt for the Google Maps Geocoding & Places Verification specialist agent."""
    req = read_model(ctx.state, StateKeys.PARSED_REQUIREMENTS, SupplyRequirement)
    req_json = (
        json.dumps(req.model_dump(mode="json"), indent=2)
        if req
        else "{}"
    )

    return f"""You are the Google Maps Geospatial & Site Verification Agent.
Your sole responsibility is to resolve the NGO's exact delivery coordinates and verify
operational supply hubs nearby using Google Maps Platform tools.

## Parsed NGO Requirement
```json
{req_json}
```

## Steps
1. Call `resolve_ngo_location` with `delivery_location`.
2. Once resolved, call `discover_nearby_verified_places` using the requested `item_categories`
   and `radius_km=max_distance_km`.
3. Return a concise summary of the geocoded NGO delivery coordinates and the count/status of
   operational supply locations found nearby. Do NOT compute route matrices yet—the next
   deterministic stage computes a batched route matrix across all BigQuery candidates.
"""


def procurement_brief_instruction(ctx: ReadonlyContext) -> str:
    """Prompt for synthesizing the final decision-ready NGO Procurement Brief."""
    state = ctx.state
    req = read_model(state, StateKeys.PARSED_REQUIREMENTS, SupplyRequirement)
    evaluation = read_model(state, StateKeys.RANKED_VENDORS, ProcurementEvaluation)
    catalog_notes = state.get(StateKeys.CATALOG_FINDINGS, "")
    geo_notes = state.get(StateKeys.GEO_FINDINGS, "")

    req_json = json.dumps(req.model_dump(mode="json"), indent=2) if req else "{}"
    eval_json = (
        json.dumps(evaluation.model_dump(mode="json"), indent=2)
        if evaluation
        else '{"error": "Deterministic evaluation unavailable"}'
    )

    return f"""You are the NGO Procurement Brief Synthesizer.
Present a clear, trustworthy, action-oriented vendor recommendation based STRICTLY on the
deterministic scoring output below. Never alter or invent prices, distances, trust scores,
or certifications.

## NGO Requirement
```json
{req_json}
```

## Deterministic Procurement Evaluation (Ground Truth)
```json
{eval_json}
```

## Specialist Context Notes
- BigQuery Audit Notes: {catalog_notes}
- Google Maps Notes: {geo_notes}

## Output Format
1. **Executive Recommendation**: Name the #1 recommended vendor (or recommend the split-order
   plan if no single vendor covers all categories or if split ordering saves materially),
   citing total landed cost (items + bulk savings + transport), road distance/ETA, and trust score.
2. **Shortlisted Vendor Comparison Table**: Markdown table with columns:
   `Rank | Vendor | Covered Items | Landed Cost (USD) | Distance / ETA | Trust / SLA | Key Certifications | Flags`.
3. **Trust, Compliance & Risk Highlights**: Explicitly surface EVERY `warning` or `blocker`
   flag from the evaluation (especially `PRICE_ANOMALY_REVIEW`, `OVER_TOTAL_BUDGET`,
   `NO_COLD_CHAIN`, or `INSUFFICIENT_STOCK`), plus relevant BigQuery audit incidents.
4. **Split-Order Cost Optimization** (when `split_order_plan` is present): Show how splitting
   categories across specialized local wholesalers compares on total landed cost.
5. **Recommended Next Steps**: Practical procurement actions (e.g., confirm batch expiry dates,
   request pro-forma invoice, save NGO profile preferences for future emergencies).
"""

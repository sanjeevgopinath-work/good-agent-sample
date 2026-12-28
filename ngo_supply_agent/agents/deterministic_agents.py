"""Deterministic ADK BaseAgent workflow stages (zero LLM tokens, 100% auditable).

Why deterministic `BaseAgent` stages inside the `SequentialAgent`?
- `LogisticsEnrichmentAgent` joins BigQuery vendor candidates with the geocoded
  NGO delivery point in a single batched Google Maps Route Matrix call,
  eliminating LLM vendor-ID hallucination and redundant per-vendor tool loops.
- `VendorScoringAgent` executes exact landed-cost arithmetic, bulk discount
  tiers, certification checks, counterfeit price-anomaly detection, and
  split-order optimization deterministically in Python.

Both agents mutate session state strictly via `EventActions(state_delta=...)` so
state transitions persist atomically across `VertexAiSessionService`.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events.event import Event
from google.adk.events.event_actions import EventActions
from google.genai import types
from typing_extensions import override

from ngo_supply_agent.clients.protocols import BackendClientError
from ngo_supply_agent.clients.registry import ClientRegistry
from ngo_supply_agent.config import get_settings
from ngo_supply_agent.context.state import (
    StateKeys,
    read_model,
    read_model_list,
    serialize_model,
    serialize_model_list,
)
from ngo_supply_agent.domain.scoring import evaluate_procurement_candidates
from ngo_supply_agent.observability.telemetry import traced_operation
from ngo_supply_agent.schemas.domain import (
    GeoPoint,
    NearbyPlaceVerification,
    PriceBenchmark,
    RouteQuote,
    SupplyRequirement,
    UrgencyLevel,
    VendorCandidate,
)

logger = logging.getLogger("ngo_supply_agent.agents")


class LogisticsEnrichmentAgent(BaseAgent):
    """Deterministic stage that batches Google Maps Routes Matrix calls for all candidates."""

    @override
    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        requirement = read_model(state, StateKeys.PARSED_REQUIREMENTS, SupplyRequirement)
        ngo_location = read_model(state, StateKeys.NGO_LOCATION, GeoPoint)
        candidates = read_model_list(
            state, StateKeys.TEMP_BQ_VENDOR_CANDIDATES, VendorCandidate
        )

        maps_client = ClientRegistry.get_maps_client()
        state_delta: dict[str, Any] = {}

        with traced_operation(
            "agent.logistics_enrichment",
            attributes={"ngo.candidate_count": len(candidates)},
        ) as span:
            # Self-healing fallback if parallel geocoding skipped or missed location
            if ngo_location is None and requirement is not None:
                try:
                    ngo_location = await maps_client.geocode_location(
                        location_query=requirement.delivery_location
                    )
                    if ngo_location is not None:
                        state_delta[StateKeys.NGO_LOCATION] = serialize_model(
                            ngo_location
                        )
                except BackendClientError as exc:
                    logger.warning("Fallback geocoding failed: %s", exc)

            if ngo_location is None:
                summary = (
                    "Logistics enrichment skipped: unable to resolve NGO delivery coordinates."
                )
                span.set_attribute("ngo.routes_computed", 0)
                yield Event(
                    invocation_id=ctx.invocation_id,
                    author=self.name,
                    branch=ctx.branch,
                    content=types.Content(
                        role="model",
                        parts=[types.Part.from_text(text=summary)],
                    ),
                    actions=EventActions(state_delta=state_delta),
                )
                return

            if not candidates:
                summary = (
                    f"Logistics enrichment skipped: no BigQuery vendor candidates available "
                    f"near {ngo_location.formatted_address}."
                )
                span.set_attribute("ngo.routes_computed", 0)
                yield Event(
                    invocation_id=ctx.invocation_id,
                    author=self.name,
                    branch=ctx.branch,
                    content=types.Content(
                        role="model",
                        parts=[types.Part.from_text(text=summary)],
                    ),
                    actions=EventActions(state_delta=state_delta),
                )
                return

            urgency = requirement.urgency if requirement else UrgencyLevel.URGENT_72H
            try:
                quotes = await maps_client.compute_route_matrix(
                    destination=ngo_location,
                    vendors=candidates,
                    urgency=urgency,
                )
            except BackendClientError as exc:
                logger.warning("Batched route matrix failed: %s", exc)
                quotes = []

            span.set_attribute("ngo.routes_computed", len(quotes))
            state_delta[StateKeys.TEMP_MAPS_ROUTE_QUOTES] = serialize_model_list(quotes)
            summary = (
                f"Computed road distance, ETA, and freight estimates for {len(quotes)} "
                f"candidate vendors delivering to {ngo_location.formatted_address} "
                f"(urgency={urgency.value})."
            )

        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            branch=ctx.branch,
            content=types.Content(
                role="model",
                parts=[types.Part.from_text(text=summary)],
            ),
            actions=EventActions(state_delta=state_delta),
        )


class VendorScoringAgent(BaseAgent):
    """Deterministic scoring, compliance audit, and split-order calculation stage."""

    price_anomaly_discount_threshold_pct: float | None = None

    @override
    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        requirement = read_model(state, StateKeys.PARSED_REQUIREMENTS, SupplyRequirement)
        ngo_location = read_model(state, StateKeys.NGO_LOCATION, GeoPoint)
        candidates = read_model_list(
            state, StateKeys.TEMP_BQ_VENDOR_CANDIDATES, VendorCandidate
        )
        routes = read_model_list(state, StateKeys.TEMP_MAPS_ROUTE_QUOTES, RouteQuote)
        nearby_places = read_model_list(
            state, StateKeys.TEMP_MAPS_NEARBY_PLACES, NearbyPlaceVerification
        )
        benchmarks = read_model_list(
            state, StateKeys.TEMP_BQ_PRICE_BENCHMARKS, PriceBenchmark
        )

        if requirement is None or ngo_location is None:
            summary = (
                "Deterministic scoring could not run because parsed requirements or "
                "resolved NGO coordinates were missing."
            )
            yield Event(
                invocation_id=ctx.invocation_id,
                author=self.name,
                branch=ctx.branch,
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text=summary)],
                ),
            )
            return

        threshold = (
            self.price_anomaly_discount_threshold_pct
            if self.price_anomaly_discount_threshold_pct is not None
            else get_settings().price_anomaly_discount_threshold_pct
        )

        with traced_operation(
            "agent.vendor_scoring",
            attributes={
                "ngo.priority_preset": requirement.priority_preset.value,
                "ngo.candidates_in": len(candidates),
            },
        ) as span:
            evaluation = evaluate_procurement_candidates(
                requirement=requirement,
                ngo_location=ngo_location,
                candidates=candidates,
                routes=routes,
                nearby_places=nearby_places,
                benchmarks=benchmarks,
                price_anomaly_discount_threshold_pct=threshold,
            )

            span.set_attribute("ngo.eligible_vendors", evaluation.eligible_candidates)
            span.set_attribute(
                "ngo.split_order_available", bool(evaluation.split_order_plan)
            )
            if evaluation.ranked_vendors:
                top = evaluation.ranked_vendors[0]
                span.set_attribute("ngo.top_vendor_id", top.vendor_id)
                span.set_attribute("ngo.top_landed_cost_usd", top.total_landed_cost_usd)
                summary = (
                    f"Ranked {evaluation.eligible_candidates} eligible vendors out of "
                    f"{evaluation.total_candidates_evaluated} candidates. "
                    f"Top vendor: {top.vendor_name} (${top.total_landed_cost_usd:,.2f}, "
                    f"{top.distance_km} km, trust {top.trust_score}/100)."
                )
            else:
                summary = (
                    f"Evaluated {evaluation.total_candidates_evaluated} candidates; "
                    "0 satisfied all mandatory NGO constraints."
                )

        state_delta = {
            StateKeys.RANKED_VENDORS: serialize_model(evaluation),
            StateKeys.TEMP_MEMORY_DIRTY: True,
        }
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            branch=ctx.branch,
            content=types.Content(
                role="model",
                parts=[types.Part.from_text(text=summary)],
            ),
            actions=EventActions(state_delta=state_delta),
        )

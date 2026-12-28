"""Integration tests executing deterministic BaseAgent stages through ADK Runner."""

from __future__ import annotations

import pytest
from google.adk.agents import SequentialAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from ngo_supply_agent.agents.deterministic_agents import (
    LogisticsEnrichmentAgent,
    VendorScoringAgent,
)
from ngo_supply_agent.clients.mock_clients import MockBigQueryVendorClient
from ngo_supply_agent.context.state import (
    StateKeys,
    read_model,
    serialize_model,
    serialize_model_list,
)
from ngo_supply_agent.schemas.domain import (
    ProcurementEvaluation,
    SupplyCategory,
    SupplyItemRequest,
    SupplyRequirement,
)


@pytest.mark.integration
async def test_logistics_and_scoring_agents_end_to_end_via_adk_runner() -> None:
    """Runs LogisticsEnrichmentAgent -> VendorScoringAgent inside a real ADK Runner.

    Intentionally omits `ngo_location` from initial state to verify the
    self-healing fallback geocoding in `LogisticsEnrichmentAgent`, and verifies
    that state deltas persist atomically through `InMemorySessionService`.
    """
    catalog = MockBigQueryVendorClient()
    vendors = await catalog.search_trusted_vendors(
        categories=[SupplyCategory.MEDICAL_KIT, SupplyCategory.RATION_PACK],
        min_trust_score=75.0,
        region_hint="Karnataka",
    )
    benchmarks = await catalog.get_price_benchmarks(
        categories=[SupplyCategory.MEDICAL_KIT, SupplyCategory.RATION_PACK],
        region="Karnataka",
    )
    req = SupplyRequirement(
        ngo_name="Integration Test NGO",
        delivery_location="Whitefield, Bengaluru",
        items=[
            SupplyItemRequest(category=SupplyCategory.MEDICAL_KIT, quantity=120),
            SupplyItemRequest(category=SupplyCategory.RATION_PACK, quantity=200),
        ],
    )

    pipeline = SequentialAgent(
        name="deterministic_tail",
        sub_agents=[
            LogisticsEnrichmentAgent(name="logistics_enrichment_agent"),
            VendorScoringAgent(name="vendor_scoring_agent"),
        ],
    )
    session_service = InMemorySessionService()
    session = await session_service.create_session(
        app_name="test_app",
        user_id="ngo-user-1",
        state={
            StateKeys.PARSED_REQUIREMENTS: serialize_model(req),
            StateKeys.TEMP_BQ_VENDOR_CANDIDATES: serialize_model_list(vendors),
            StateKeys.TEMP_BQ_PRICE_BENCHMARKS: serialize_model_list(benchmarks),
        },
    )

    runner = Runner(
        app_name="test_app",
        agent=pipeline,
        session_service=session_service,
    )

    emitted_authors: list[str] = []
    async for event in runner.run_async(
        user_id="ngo-user-1",
        session_id=session.id,
        new_message=types.Content(
            role="user",
            parts=[types.Part.from_text(text="Compute logistics and rank vendors.")],
        ),
    ):
        emitted_authors.append(event.author)

    assert emitted_authors == ["logistics_enrichment_agent", "vendor_scoring_agent"]

    updated_session = await session_service.get_session(
        app_name="test_app", user_id="ngo-user-1", session_id=session.id
    )
    assert updated_session is not None
    assert StateKeys.NGO_LOCATION in updated_session.state
    evaluation = read_model(
        updated_session.state, StateKeys.RANKED_VENDORS, ProcurementEvaluation
    )
    assert evaluation is not None
    assert evaluation.eligible_candidates >= 3
    assert evaluation.ranked_vendors[0].vendor_id == "VND-BLR-001"
    assert len(evaluation.split_order_plan) == 2

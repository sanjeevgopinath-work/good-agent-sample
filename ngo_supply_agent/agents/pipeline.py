"""Multi-agent orchestration graph and ADK App assembly.

Architecture Overview:
    ngo_procurement_coordinator (LlmAgent, root)
        ├── Tools: PreloadMemoryTool, LoadMemoryTool,
        │          save_ngo_procurement_preferences,
        │          get_ngo_procurement_preferences,
        │          get_vendor_trust_and_price_audit
        └── Sub-Agent: ngo_sourcing_pipeline (SequentialAgent)
            ├── 1. requirement_intake_agent (LlmAgent -> SupplyRequirement schema)
            ├── 2. parallel_discovery_stage (ParallelAgent)
            │   ├── catalog_and_trust_agent (LlmAgent -> BigQuery tools)
            │   └── geospatial_logistics_agent (LlmAgent -> Maps Geocode + Places)
            ├── 3. logistics_enrichment_agent (BaseAgent -> Batched Maps Route Matrix)
            ├── 4. vendor_scoring_agent (BaseAgent -> Deterministic Cost/Trust/Anomaly)
            └── 5. procurement_brief_agent (LlmAgent -> Decision-Ready Procurement Brief)
"""

from __future__ import annotations

import warnings

from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.apps.app import App, EventsCompactionConfig
from google.adk.plugins import ReflectAndRetryToolPlugin
from google.adk.tools.load_memory_tool import LoadMemoryTool
from google.adk.tools.preload_memory_tool import PreloadMemoryTool
from google.genai import types

from ngo_supply_agent.agents.deterministic_agents import (
    LogisticsEnrichmentAgent,
    VendorScoringAgent,
)
from ngo_supply_agent.config import Settings, get_settings
from ngo_supply_agent.context.instructions import (
    catalog_and_trust_instruction,
    coordinator_instruction,
    geospatial_logistics_instruction,
    procurement_brief_instruction,
    requirement_intake_instruction,
)
from ngo_supply_agent.context.state import StateKeys
from ngo_supply_agent.observability.plugins import (
    ObservabilityAndGuardrailPlugin,
    SelectiveMemoryPersistencePlugin,
)
from ngo_supply_agent.schemas.domain import SupplyRequirement
from ngo_supply_agent.tools.bigquery_tools import (
    get_vendor_trust_and_price_audit,
    query_trusted_vendors,
)
from ngo_supply_agent.tools.maps_tools import (
    discover_nearby_verified_places,
    resolve_ngo_location,
)
from ngo_supply_agent.tools.profile_tools import (
    get_ngo_procurement_preferences,
    save_ngo_procurement_preferences,
)


def build_sourcing_pipeline(settings: Settings | None = None) -> SequentialAgent:
    """Constructs the deterministic 5-stage NGO vendor sourcing pipeline."""
    cfg = settings or get_settings()

    requirement_intake_agent = LlmAgent(
        name="requirement_intake_agent",
        model=cfg.intake_model,
        description=(
            "Extracts and validates NGO relief supply requirements into the "
            "structured SupplyRequirement schema."
        ),
        instruction=requirement_intake_instruction,
        output_schema=SupplyRequirement,
        output_key=StateKeys.PARSED_REQUIREMENTS,
        generate_content_config=types.GenerateContentConfig(temperature=0.0),
    )

    catalog_and_trust_agent = LlmAgent(
        name="catalog_and_trust_agent",
        model=cfg.agent_model,
        description=(
            "Queries BigQuery trusted vendor registry, bulk pricing tiers, "
            "compliance audits, and regional price benchmarks."
        ),
        instruction=catalog_and_trust_instruction,
        tools=[query_trusted_vendors, get_vendor_trust_and_price_audit],
        output_key=StateKeys.CATALOG_FINDINGS,
        generate_content_config=types.GenerateContentConfig(temperature=0.1),
    )

    geospatial_logistics_agent = LlmAgent(
        name="geospatial_logistics_agent",
        model=cfg.agent_model,
        description=(
            "Geocodes the NGO delivery location and verifies nearby operational "
            "supply depots via Google Maps Platform."
        ),
        instruction=geospatial_logistics_instruction,
        tools=[resolve_ngo_location, discover_nearby_verified_places],
        output_key=StateKeys.GEO_FINDINGS,
        generate_content_config=types.GenerateContentConfig(temperature=0.1),
    )

    with warnings.catch_warnings():
        # ParallelAgent & SequentialAgent remain the supported workflow containers
        # when composed beneath an LlmAgent coordinator in ADK 2.x.
        warnings.simplefilter("ignore", DeprecationWarning)
        parallel_discovery_stage = ParallelAgent(
            name="parallel_discovery_stage",
            description=(
                "Runs BigQuery vendor catalog lookup and Google Maps geospatial "
                "verification concurrently."
            ),
            sub_agents=[catalog_and_trust_agent, geospatial_logistics_agent],
        )

    logistics_enrichment_agent = LogisticsEnrichmentAgent(
        name="logistics_enrichment_agent",
        description=(
            "Computes batched Google Maps road distances, ETAs, and freight "
            "estimates for all shortlisted BigQuery vendor candidates."
        ),
    )

    vendor_scoring_agent = VendorScoringAgent(
        name="vendor_scoring_agent",
        description=(
            "Deterministically calculates total landed cost, multi-criteria scores, "
            "counterfeit/compliance flags, and split-order alternatives."
        ),
        price_anomaly_discount_threshold_pct=cfg.price_anomaly_discount_threshold_pct,
    )

    procurement_brief_agent = LlmAgent(
        name="procurement_brief_agent",
        model=cfg.agent_model,
        description=(
            "Synthesizes a grounded, decision-ready NGO procurement brief from "
            "the deterministic ranking output."
        ),
        instruction=procurement_brief_instruction,
        output_key=StateKeys.LAST_PROCUREMENT_SUMMARY,
        generate_content_config=types.GenerateContentConfig(temperature=0.2),
    )

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        return SequentialAgent(
            name="ngo_sourcing_pipeline",
            description=(
                "End-to-end vendor sourcing workflow: extracts structured NGO "
                "requirements, runs BigQuery vendor discovery and Google Maps "
                "verification in parallel, computes batched delivery logistics, "
                "scores landed cost and trust deterministically, and produces a "
                "grounded procurement brief."
            ),
            sub_agents=[
                requirement_intake_agent,
                parallel_discovery_stage,
                logistics_enrichment_agent,
                vendor_scoring_agent,
                procurement_brief_agent,
            ],
        )


def build_root_agent(settings: Settings | None = None) -> LlmAgent:
    """Constructs the conversational root NGO Procurement Coordinator."""
    cfg = settings or get_settings()
    sourcing_pipeline = build_sourcing_pipeline(cfg)

    return LlmAgent(
        name="ngo_procurement_coordinator",
        model=cfg.agent_model,
        description=(
            "Conversational coordinator helping NGOs identify trusted, low-cost "
            "local relief supply vendors near their operations."
        ),
        instruction=coordinator_instruction,
        tools=[
            PreloadMemoryTool(),
            LoadMemoryTool(),
            save_ngo_procurement_preferences,
            get_ngo_procurement_preferences,
            get_vendor_trust_and_price_audit,
        ],
        sub_agents=[sourcing_pipeline],
        generate_content_config=types.GenerateContentConfig(temperature=0.2),
    )


def build_app(settings: Settings | None = None) -> App:
    """Assembles the top-level ADK `App` with plugins and context compaction."""
    cfg = settings or get_settings()
    root_agent = build_root_agent(cfg)

    return App(
        name=cfg.app_name,
        root_agent=root_agent,
        plugins=[
            ObservabilityAndGuardrailPlugin(
                max_tool_calls_per_invocation=cfg.max_tool_calls_per_invocation,
                default_min_trust_score=cfg.default_min_trust_score,
                default_search_radius_km=cfg.default_search_radius_km,
            ),
            ReflectAndRetryToolPlugin(
                max_retries=2,
                throw_exception_if_retry_exceeded=False,
            ),
            SelectiveMemoryPersistencePlugin(),
        ],
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=cfg.compaction_interval,
            overlap_size=cfg.compaction_overlap_size,
        ),
    )

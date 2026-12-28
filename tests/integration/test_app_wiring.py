"""Integration tests verifying ADK App topology and Agent Runtime compatibility."""

from __future__ import annotations

import copy

import pytest
from google.adk.apps.app import App

import ngo_supply_agent
from ngo_supply_agent.agents.pipeline import build_app


@pytest.mark.integration
def test_app_exports_and_multi_agent_topology() -> None:
    app = ngo_supply_agent.app
    assert isinstance(app, App)
    assert app.root_agent is ngo_supply_agent.root_agent
    assert app.root_agent is not None
    assert app.root_agent.name == "ngo_procurement_coordinator"

    # Verify plugins and context compaction are registered
    plugin_names = [p.name for p in app.plugins]
    assert "ngo_observability_and_guardrails" in plugin_names
    assert "ngo_selective_memory_persistence" in plugin_names
    assert len(app.plugins) == 3
    assert app.events_compaction_config is not None
    assert app.events_compaction_config.compaction_interval == 6

    # Verify 5-stage sourcing pipeline under coordinator
    assert len(app.root_agent.sub_agents) == 1
    pipeline = app.root_agent.sub_agents[0]
    assert pipeline.name == "ngo_sourcing_pipeline"
    stage_names = [a.name for a in pipeline.sub_agents]
    assert stage_names == [
        "requirement_intake_agent",
        "parallel_discovery_stage",
        "logistics_enrichment_agent",
        "vendor_scoring_agent",
        "procurement_brief_agent",
    ]
    parallel = pipeline.sub_agents[1]
    assert [a.name for a in parallel.sub_agents] == [
        "catalog_and_trust_agent",
        "geospatial_logistics_agent",
    ]


@pytest.mark.integration
def test_app_is_deepcopy_safe_for_vertex_agent_runtime_clone() -> None:
    """AdkApp.clone() deep-copies the App before deployment; this must never fail."""
    app = build_app()
    cloned = copy.deepcopy(app)
    assert cloned.name == app.name
    assert cloned.root_agent is not None
    assert app.root_agent is not None
    assert cloned.root_agent.name == app.root_agent.name
    assert len(cloned.plugins) == len(app.plugins)

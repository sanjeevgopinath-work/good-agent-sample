"""Unit tests for typed state helpers, dynamic InstructionProviders, and memory factories."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.adk.memory import InMemoryMemoryService
from google.adk.sessions import InMemorySessionService

from ngo_supply_agent.context.instructions import (
    catalog_and_trust_instruction,
    coordinator_instruction,
    geospatial_logistics_instruction,
    procurement_brief_instruction,
    requirement_intake_instruction,
)
from ngo_supply_agent.context.state import (
    StateKeys,
    read_model,
    read_model_list,
    serialize_model,
)
from ngo_supply_agent.memory.services import build_memory_service, build_session_service
from ngo_supply_agent.schemas.domain import (
    GeoPoint,
    NgoProfile,
    SupplyCategory,
    SupplyItemRequest,
    SupplyRequirement,
)


@pytest.mark.unit
def test_state_serialization_handles_dict_json_and_corrupt_values() -> None:
    point = GeoPoint(
        latitude=12.97,
        longitude=77.59,
        formatted_address="Bengaluru, India",
        city="Bengaluru",
    )
    state = {
        "as_dict": serialize_model(point),
        "as_json": point.model_dump_json(),
        "as_model": point,
        "corrupt": {"latitude": "not-a-float"},
        "list_mixed": [serialize_model(point), {"bad": True}],
    }
    assert read_model(state, "as_dict", GeoPoint) == point
    assert read_model(state, "as_json", GeoPoint) == point
    assert read_model(state, "as_model", GeoPoint) == point
    assert read_model(state, "corrupt", GeoPoint) is None
    assert read_model(state, "missing", GeoPoint) is None
    assert read_model_list(state, "list_mixed", GeoPoint) == [point]


@pytest.mark.unit
def test_instruction_providers_render_with_empty_and_populated_state() -> None:
    empty_ctx = SimpleNamespace(state={})
    assert "NGO Relief Supply" in coordinator_instruction(empty_ctx)  # type: ignore[arg-type]
    assert "SupplyRequirement" in requirement_intake_instruction(empty_ctx)  # type: ignore[arg-type]
    assert "BigQuery" in catalog_and_trust_instruction(empty_ctx)  # type: ignore[arg-type]
    assert "Google Maps" in geospatial_logistics_instruction(empty_ctx)  # type: ignore[arg-type]
    assert "Procurement Brief" in procurement_brief_instruction(empty_ctx)  # type: ignore[arg-type]

    profile = NgoProfile(
        ngo_name="CareSouth Foundation",
        default_location="Chennai",
        min_trust_score=88.0,
        required_certifications=["WHO-GMP"],
    )
    req = SupplyRequirement(
        ngo_name="CareSouth Foundation",
        delivery_location="Chennai",
        items=[SupplyItemRequest(category=SupplyCategory.MEDICAL_KIT, quantity=100)],
    )
    populated_ctx = SimpleNamespace(
        state={
            StateKeys.USER_NGO_PROFILE: serialize_model(profile),
            StateKeys.PARSED_REQUIREMENTS: serialize_model(req),
        }
    )
    rendered = coordinator_instruction(populated_ctx)  # type: ignore[arg-type]
    assert "CareSouth Foundation" in rendered
    assert "WHO-GMP" in rendered


@pytest.mark.unit
def test_memory_and_session_factories_default_to_in_memory_locally() -> None:
    assert isinstance(build_session_service(), InMemorySessionService)
    assert isinstance(build_memory_service(), InMemoryMemoryService)

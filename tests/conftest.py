"""Shared pytest fixtures for hermetic offline testing."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from ngo_supply_agent.clients.mock_clients import (
    MockBigQueryVendorClient,
    MockGoogleMapsClient,
)
from ngo_supply_agent.clients.registry import ClientRegistry
from ngo_supply_agent.config import reset_settings_cache


@dataclass
class FakeToolContext:
    """Lightweight stand-in for ADK `ToolContext` in focused unit tests."""

    state: dict[str, Any] = field(default_factory=dict)
    agent_name: str = "test_agent"
    function_call_id: str | None = "call-1"


@pytest.fixture(autouse=True)
def _isolate_env_and_clients(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Forces mock backend and fresh registries for every test."""
    monkeypatch.setenv("NGO_DATA_BACKEND", "mock")
    monkeypatch.setenv("NGO_LOG_JSON", "false")
    reset_settings_cache()
    with ClientRegistry.override(
        catalog_client=MockBigQueryVendorClient(),
        maps_client=MockGoogleMapsClient(),
    ):
        yield
    ClientRegistry.reset()
    reset_settings_cache()


@pytest.fixture
def tool_context() -> FakeToolContext:
    return FakeToolContext()

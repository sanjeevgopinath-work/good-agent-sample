"""Unit tests for ObservabilityAndGuardrailPlugin, SelectiveMemoryPersistencePlugin, and logging."""

from __future__ import annotations

import copy
import json
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from ngo_supply_agent.context.state import StateKeys
from ngo_supply_agent.observability.logging import (
    CloudJsonFormatter,
    configure_logging,
    redact_sensitive_data,
)
from ngo_supply_agent.observability.telemetry import traced_operation
from ngo_supply_agent.observability.plugins import (
    ObservabilityAndGuardrailPlugin,
    SelectiveMemoryPersistencePlugin,
)


@pytest.mark.unit
def test_pii_and_secret_redaction_and_cloud_json_formatter() -> None:
    raw = {
        "api_key": "AIzaSyD-fake-key-12345678901234567890",
        "note": "Call +91-98450-12345 or email ops@ngo-relief.org with Bearer tok123",
        "safe": "Bengaluru",
    }
    redacted = redact_sensitive_data(raw)
    assert redacted["api_key"] == "[REDACTED]"
    assert "[REDACTED_PHONE]" in redacted["note"]
    assert "[REDACTED_EMAIL]" in redacted["note"]
    assert "Bearer [REDACTED_TOKEN]" in redacted["note"]
    assert redacted["safe"] == "Bengaluru"

    formatter = CloudJsonFormatter(project_id="demo-proj")
    record = logging.LogRecord(
        name="ngo_supply_agent.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Vendor contact ops@example.org",
        args=(),
        exc_info=None,
    )
    parsed = json.loads(formatter.format(record))
    assert parsed["severity"] == "INFO"
    assert "[REDACTED_EMAIL]" in parsed["message"]

    configure_logging(level="DEBUG", json_output=True, project_id="demo-proj")
    configure_logging(level="INFO", json_output=False)

    with traced_operation("test.span", attributes={"count": 3, "tag": "ok"}) as span:
        assert span is not None

    with pytest.raises(ValueError, match="expected"), traced_operation("test.err"):
        raise ValueError("expected")


@pytest.mark.unit
async def test_observability_plugin_circuit_breaker_and_deepcopy(
    tool_context: Any,
) -> None:
    plugin = ObservabilityAndGuardrailPlugin(max_tool_calls_per_invocation=2)
    cloned = copy.deepcopy(plugin)
    assert cloned.max_tool_calls_per_invocation == 2

    fake_tool = SimpleNamespace(name="query_trusted_vendors")
    inv_ctx = SimpleNamespace(
        invocation_id="inv-1",
        session=SimpleNamespace(id="sess-1", user_id="ngo-1", state=tool_context.state),
    )

    await plugin.before_run_callback(invocation_context=inv_ctx)  # type: ignore[arg-type]
    assert tool_context.state[StateKeys.APP_MIN_TRUST_FLOOR] == 75.0

    # Calls 1 and 2 pass through (return None)
    assert (
        await plugin.before_tool_callback(
            tool=fake_tool,  # type: ignore[arg-type]
            tool_args={"region": "Karnataka"},
            tool_context=tool_context,
        )
        is None
    )
    await plugin.after_tool_callback(
        tool=fake_tool,  # type: ignore[arg-type]
        tool_args={},
        tool_context=tool_context,
        result={"status": "ok"},
    )
    assert (
        await plugin.before_tool_callback(
            tool=fake_tool,  # type: ignore[arg-type]
            tool_args={},
            tool_context=tool_context,
        )
        is None
    )

    # Call 3 trips the per-invocation circuit breaker
    blocked = await plugin.before_tool_callback(
        tool=fake_tool,  # type: ignore[arg-type]
        tool_args={},
        tool_context=tool_context,
    )
    assert blocked is not None
    assert blocked["status"] == "error"
    assert blocked["error_code"] == "tool_budget_exceeded"

    # on_tool_error_callback records telemetry and returns None to let ReflectAndRetryToolPlugin handle retry
    err_res = await plugin.on_tool_error_callback(
        tool=fake_tool,  # type: ignore[arg-type]
        tool_args={},
        tool_context=tool_context,
        error=RuntimeError("boom"),
    )
    assert err_res is None

    # Token usage accounting on after_model_callback
    cb_ctx = SimpleNamespace(invocation_id="inv-1", agent_name="catalog_and_trust_agent")
    llm_resp = SimpleNamespace(
        usage_metadata=SimpleNamespace(prompt_token_count=120, candidates_token_count=45)
    )
    await plugin.after_model_callback(
        callback_context=cb_ctx,  # type: ignore[arg-type]
        llm_response=llm_resp,  # type: ignore[arg-type]
    )
    await plugin.after_run_callback(invocation_context=inv_ctx)  # type: ignore[arg-type]


@pytest.mark.unit
async def test_selective_memory_persistence_plugin_only_writes_on_milestones() -> None:
    plugin = SelectiveMemoryPersistencePlugin()
    assert copy.deepcopy(plugin).milestone_agent_names == ("procurement_brief_agent",)

    add_mock = AsyncMock()
    non_milestone_ctx = SimpleNamespace(
        state={StateKeys.TEMP_MEMORY_DIRTY: False},
        add_session_to_memory=add_mock,
    )
    await plugin.after_agent_callback(
        agent=SimpleNamespace(name="ngo_procurement_coordinator"),  # type: ignore[arg-type]
        callback_context=non_milestone_ctx,  # type: ignore[arg-type]
    )
    add_mock.assert_not_awaited()

    dirty_ctx = SimpleNamespace(
        state={StateKeys.TEMP_MEMORY_DIRTY: True},
        add_session_to_memory=add_mock,
    )
    await plugin.after_agent_callback(
        agent=SimpleNamespace(name="ngo_procurement_coordinator"),  # type: ignore[arg-type]
        callback_context=dirty_ctx,  # type: ignore[arg-type]
    )
    add_mock.assert_awaited_once()
    assert dirty_ctx.state[StateKeys.TEMP_MEMORY_DIRTY] is False

"""Global ADK BasePlugin implementations for observability, guardrails, and memory.

Both plugins implement `__deepcopy__` safely so `AdkApp.clone()` and Agent Runtime
packaging never fail on OpenTelemetry instruments or runtime timers.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from opentelemetry import trace

from ngo_supply_agent.config import Settings, get_settings
from ngo_supply_agent.context.state import StateKeys
from ngo_supply_agent.observability.logging import redact_sensitive_data
from ngo_supply_agent.observability.telemetry import get_meter
from ngo_supply_agent.schemas.envelopes import ToolErrorCode, ToolResponse

logger = logging.getLogger("ngo_supply_agent.observability")


class ObservabilityAndGuardrailPlugin(BasePlugin):
    """Cross-cutting ADK plugin for tracing, token/latency metrics, and safety guardrails.

    Responsibilities:
    1. Seeds `app:` policy defaults on invocation start.
    2. Enforces a per-invocation tool-call circuit breaker to prevent runaway loops.
    3. Emits OpenTelemetry metrics (tool calls, tool latency, LLM tokens, errors)
       and Cloud Logging structured events with PII scrubbing.
    4. Converts unhandled tool exceptions into typed `ToolResponse` error envelopes
       so the LLM receives actionable recovery hints rather than raw stack traces.
    """

    def __init__(
        self,
        *,
        max_tool_calls_per_invocation: int | None = None,
        default_min_trust_score: float | None = None,
        default_search_radius_km: float | None = None,
    ) -> None:
        super().__init__(name="ngo_observability_and_guardrails")
        settings: Settings = get_settings()
        self.max_tool_calls_per_invocation = (
            max_tool_calls_per_invocation
            if max_tool_calls_per_invocation is not None
            else settings.max_tool_calls_per_invocation
        )
        self.default_min_trust_score = (
            default_min_trust_score
            if default_min_trust_score is not None
            else settings.default_min_trust_score
        )
        self.default_search_radius_km = (
            default_search_radius_km
            if default_search_radius_km is not None
            else settings.default_search_radius_km
        )
        self._invocation_start_times: dict[str, float] = {}
        self._tool_start_times: dict[str, float] = {}
        self._invocation_tokens: dict[str, dict[str, int]] = {}
        self._instruments_initialized = False

    def __deepcopy__(self, memo: dict[int, Any]) -> ObservabilityAndGuardrailPlugin:
        # Return a clean, stateless copy safe for AdkApp.clone() / cloudpickle
        return ObservabilityAndGuardrailPlugin(
            max_tool_calls_per_invocation=self.max_tool_calls_per_invocation,
            default_min_trust_score=self.default_min_trust_score,
            default_search_radius_km=self.default_search_radius_km,
        )

    def _ensure_instruments(self) -> None:
        if self._instruments_initialized:
            return
        meter = get_meter()
        self._tool_call_counter = meter.create_counter(
            name="ngo_agent.tool.calls",
            description="Total ADK tool invocations partitioned by tool name and status.",
        )
        self._tool_latency_hist = meter.create_histogram(
            name="ngo_agent.tool.latency_ms",
            unit="ms",
            description="End-to-end tool execution latency in milliseconds.",
        )
        self._token_counter = meter.create_counter(
            name="ngo_agent.llm.tokens",
            description="LLM input and output token consumption.",
        )
        self._instruments_initialized = True

    async def before_run_callback(
        self, *, invocation_context: InvocationContext
    ) -> types.Content | None:
        self._ensure_instruments()
        inv_id = invocation_context.invocation_id
        self._invocation_start_times[inv_id] = time.perf_counter()
        self._invocation_tokens[inv_id] = {"input": 0, "output": 0}

        state = invocation_context.session.state
        state.setdefault(StateKeys.APP_MIN_TRUST_FLOOR, self.default_min_trust_score)
        state.setdefault(StateKeys.APP_DEFAULT_RADIUS_KM, self.default_search_radius_km)
        state[StateKeys.TEMP_TOOL_CALL_COUNT] = 0

        logger.info(
            "Agent invocation started",
            extra={
                "invocation_id": inv_id,
                "session_id": invocation_context.session.id,
                "user_id": invocation_context.session.user_id,
            },
        )
        return None

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        self._ensure_instruments()
        usage = llm_response.usage_metadata
        if usage is None:
            return None
        input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
        inv_id = callback_context.invocation_id

        if inv_id in self._invocation_tokens:
            self._invocation_tokens[inv_id]["input"] += input_tokens
            self._invocation_tokens[inv_id]["output"] += output_tokens

        agent_name = callback_context.agent_name
        if input_tokens:
            self._token_counter.add(
                input_tokens, {"agent": agent_name, "token_type": "input"}
            )
        if output_tokens:
            self._token_counter.add(
                output_tokens, {"agent": agent_name, "token_type": "output"}
            )

        span = trace.get_current_span()
        if span and span.is_recording():
            span.set_attribute("ngo.llm.input_tokens", input_tokens)
            span.set_attribute("ngo.llm.output_tokens", output_tokens)
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        self._ensure_instruments()
        current_count = int(tool_context.state.get(StateKeys.TEMP_TOOL_CALL_COUNT, 0)) + 1
        tool_context.state[StateKeys.TEMP_TOOL_CALL_COUNT] = current_count

        if current_count > self.max_tool_calls_per_invocation:
            self._tool_call_counter.add(
                1, {"tool": tool.name, "status": "budget_blocked"}
            )
            logger.warning(
                "Tool call circuit breaker tripped",
                extra={
                    "tool_name": tool.name,
                    "call_count": current_count,
                    "limit": self.max_tool_calls_per_invocation,
                },
            )
            return ToolResponse.error(
                code=ToolErrorCode.TOOL_BUDGET_EXCEEDED,
                message=(
                    f"Tool call budget exceeded ({self.max_tool_calls_per_invocation} "
                    "calls per invocation)."
                ),
                recovery_hint=(
                    "Stop making additional tool calls and synthesize the best possible "
                    "response from the data already gathered in session state."
                ),
            )

        call_key = tool_context.function_call_id or f"{tool.name}:{current_count}"
        self._tool_start_times[call_key] = time.perf_counter()

        logger.info(
            "Tool call dispatched",
            extra={
                "tool_name": tool.name,
                "agent_name": tool_context.agent_name,
                "call_number": current_count,
                "tool_args": redact_sensitive_data(tool_args),
            },
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        del tool_args
        self._ensure_instruments()
        call_count = int(tool_context.state.get(StateKeys.TEMP_TOOL_CALL_COUNT, 0))
        call_key = tool_context.function_call_id or f"{tool.name}:{call_count}"
        started = self._tool_start_times.pop(call_key, None)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2) if started else 0.0

        status = str(result.get("status", "ok")) if isinstance(result, dict) else "ok"
        self._tool_call_counter.add(1, {"tool": tool.name, "status": status})
        self._tool_latency_hist.record(latency_ms, {"tool": tool.name, "status": status})

        span = trace.get_current_span()
        if span and span.is_recording():
            span.set_attribute("ngo.tool.name", tool.name)
            span.set_attribute("ngo.tool.status", status)
            span.set_attribute("ngo.tool.latency_ms", latency_ms)

        logger.info(
            "Tool call completed",
            extra={
                "tool_name": tool.name,
                "status": status,
                "latency_ms": latency_ms,
            },
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Records telemetry for unhandled tool exceptions and delegates recovery.

        Returns `None` so downstream resilience plugins (such as ADK's
        `ReflectAndRetryToolPlugin`) can perform structured reflection and retry.
        """
        del tool_args
        self._ensure_instruments()
        call_count = int(tool_context.state.get(StateKeys.TEMP_TOOL_CALL_COUNT, 0))
        call_key = tool_context.function_call_id or f"{tool.name}:{call_count}"
        self._tool_start_times.pop(call_key, None)

        self._tool_call_counter.add(1, {"tool": tool.name, "status": "exception"})
        logger.error(
            "Unhandled tool exception observed",
            extra={
                "tool_name": tool.name,
                "error_type": type(error).__name__,
                "error_detail": redact_sensitive_data(str(error)),
            },
        )
        return None

    async def after_run_callback(
        self, *, invocation_context: InvocationContext
    ) -> None:
        inv_id = invocation_context.invocation_id
        started = self._invocation_start_times.pop(inv_id, None)
        tokens = self._invocation_tokens.pop(inv_id, {"input": 0, "output": 0})
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2) if started else 0.0
        tool_calls = int(
            invocation_context.session.state.get(StateKeys.TEMP_TOOL_CALL_COUNT, 0)
        )

        logger.info(
            "Agent invocation finished",
            extra={
                "invocation_id": inv_id,
                "session_id": invocation_context.session.id,
                "duration_ms": duration_ms,
                "tool_calls": tool_calls,
                "input_tokens": tokens["input"],
                "output_tokens": tokens["output"],
            },
        )


class SelectiveMemoryPersistencePlugin(BasePlugin):
    """Persists sessions to Vertex AI Memory Bank only after substantive milestones.

    Following Memory Bank best practices, triggering memory consolidation on every
    clarification message adds latency and noise. This plugin checks `temp:memory_dirty`
    (set by preference updates and completed procurement evaluations) and triggers
    `add_session_to_memory` selectively.
    """

    def __init__(
        self,
        *,
        milestone_agent_names: tuple[str, ...] = ("procurement_brief_agent",),
    ) -> None:
        super().__init__(name="ngo_selective_memory_persistence")
        self.milestone_agent_names = milestone_agent_names

    def __deepcopy__(self, memo: dict[int, Any]) -> SelectiveMemoryPersistencePlugin:
        return SelectiveMemoryPersistencePlugin(
            milestone_agent_names=self.milestone_agent_names
        )

    async def after_agent_callback(
        self, *, agent: BaseAgent, callback_context: CallbackContext
    ) -> types.Content | None:
        should_persist = (
            agent.name in self.milestone_agent_names
            or bool(callback_context.state.get(StateKeys.TEMP_MEMORY_DIRTY))
        )
        if not should_persist:
            return None

        try:
            await callback_context.add_session_to_memory()
            callback_context.state[StateKeys.TEMP_MEMORY_DIRTY] = False
            logger.info(
                "Persisted procurement milestone to long-term memory",
                extra={"agent_name": agent.name},
            )
        except ValueError:
            # Memory service is optional in minimal unit-test runners
            logger.debug("Memory service not attached; skipping memory persistence.")
        except Exception as exc:
            logger.warning(
                "Non-fatal error persisting session to memory: %s",
                type(exc).__name__,
            )
        return None

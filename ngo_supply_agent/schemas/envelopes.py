"""Standardized tool response envelopes for clean LLM-tool interfaces.

Returning a predictable envelope (status, data, warnings, error_code,
recovery_hint) prevents raw stack traces from polluting context windows and
gives the LLM deterministic recovery guidance when a backend call fails or
returns zero matches.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ToolStatus(StrEnum):
    """Outcome state of every ADK tool invocation."""

    OK = "ok"
    NOT_FOUND = "not_found"
    PARTIAL = "partial"
    ERROR = "error"


class ToolErrorCode(StrEnum):
    """Machine-readable error taxonomy for observability and retry logic."""

    INVALID_INPUT = "invalid_input"
    MISSING_PREREQUISITE_STATE = "missing_prerequisite_state"
    BIGQUERY_TIMEOUT = "bigquery_timeout"
    BIGQUERY_BYTES_EXCEEDED = "bigquery_bytes_exceeded"
    MAPS_API_ERROR = "maps_api_error"
    GEOCODE_NOT_FOUND = "geocode_not_found"
    TOOL_BUDGET_EXCEEDED = "tool_budget_exceeded"
    BACKEND_UNAVAILABLE = "backend_unavailable"


class ToolResponse(BaseModel):
    """Canonical return shape for all custom tools in this repository."""

    model_config = ConfigDict(extra="forbid")

    status: ToolStatus
    data: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    error_code: ToolErrorCode | None = None
    error_message: str | None = None
    recovery_hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializes into a compact, JSON-safe dictionary for ADK FunctionResponse."""
        return self.model_dump(mode="json", exclude_none=True)

    @classmethod
    def ok(
        cls,
        data: dict[str, Any],
        *,
        warnings: list[str] | None = None,
    ) -> dict[str, Any]:
        return cls(
            status=ToolStatus.OK,
            data=data,
            warnings=warnings or [],
        ).to_dict()

    @classmethod
    def not_found(
        cls,
        *,
        message: str,
        recovery_hint: str,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return cls(
            status=ToolStatus.NOT_FOUND,
            data=data or {},
            error_message=message,
            recovery_hint=recovery_hint,
        ).to_dict()

    @classmethod
    def error(
        cls,
        *,
        code: ToolErrorCode,
        message: str,
        recovery_hint: str,
    ) -> dict[str, Any]:
        return cls(
            status=ToolStatus.ERROR,
            error_code=code,
            error_message=message,
            recovery_hint=recovery_hint,
        ).to_dict()

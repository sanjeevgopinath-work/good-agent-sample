"""Typed ADK session state schema and serialization helpers.

ADK supports four state scopes via key prefixes:
- `app:*`   -> Global policy/config shared across all users of the app.
- `user:*`  -> Durable NGO preferences persisted across sessions for a user.
- `<bare>`  -> Session-scoped state shared across turns & sub-agents.
- `temp:*`  -> Invocation-scoped scratchpad cleared automatically after a turn.

Centralizing all keys here prevents silent typos and keeps raw bulk payloads
(BigQuery rows, Maps matrices) in state rather than inflating LLM prompts.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any, Final, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)


class StateReader(Protocol):
    """Minimal read interface matching both Python Mapping and ADK `State`."""

    def get(self, key: str, default: Any = None) -> Any: ...


class StateKeys:
    """Canonical ADK state keys partitioned by lifecycle scope."""

    # --- App-scoped policy defaults (shared across all NGOs) ---
    APP_MIN_TRUST_FLOOR: Final[str] = "app:min_trust_floor"
    APP_DEFAULT_RADIUS_KM: Final[str] = "app:default_radius_km"

    # --- User-scoped durable profile (persists across sessions) ---
    USER_NGO_PROFILE: Final[str] = "user:ngo_profile"

    # --- Session-scoped active procurement state ---
    PARSED_REQUIREMENTS: Final[str] = "parsed_requirements"
    NGO_LOCATION: Final[str] = "ngo_location"
    CATALOG_FINDINGS: Final[str] = "catalog_findings"
    GEO_FINDINGS: Final[str] = "geo_findings"
    RANKED_VENDORS: Final[str] = "ranked_vendors"
    LAST_PROCUREMENT_SUMMARY: Final[str] = "last_procurement_summary"

    # --- Invocation-scoped scratchpad (cleared automatically by ADK) ---
    TEMP_BQ_VENDOR_CANDIDATES: Final[str] = "temp:bq_vendor_candidates"
    TEMP_BQ_PRICE_BENCHMARKS: Final[str] = "temp:bq_price_benchmarks"
    TEMP_MAPS_NEARBY_PLACES: Final[str] = "temp:maps_nearby_places"
    TEMP_MAPS_ROUTE_QUOTES: Final[str] = "temp:maps_route_quotes"
    TEMP_TOOL_CALL_COUNT: Final[str] = "temp:tool_call_count"
    TEMP_MEMORY_DIRTY: Final[str] = "temp:memory_dirty"


def serialize_model(model: BaseModel) -> dict[str, Any]:
    """Serializes a Pydantic model into a JSON-safe dict for ADK state deltas."""
    return model.model_dump(mode="json")


def serialize_model_list(models: Sequence[BaseModel]) -> list[dict[str, Any]]:
    """Serializes a sequence of Pydantic models into JSON-safe dicts."""
    return [m.model_dump(mode="json") for m in models]


def read_model(
    state: StateReader,
    key: str,
    model_cls: type[ModelT],
) -> ModelT | None:
    """Safely parses a Pydantic model from ADK state (accepts dict, JSON str, or model)."""
    raw = state.get(key)
    if raw is None:
        return None
    if isinstance(raw, model_cls):
        return raw
    try:
        if isinstance(raw, str):
            return model_cls.model_validate_json(raw)
        if isinstance(raw, Mapping):
            return model_cls.model_validate(dict(raw))
    except (ValidationError, json.JSONDecodeError, TypeError) as exc:
        logger.warning(
            "Failed to deserialize state key '%s' as %s: %s",
            key,
            model_cls.__name__,
            exc,
        )
    return None


def read_model_list(
    state: StateReader,
    key: str,
    model_cls: type[ModelT],
) -> list[ModelT]:
    """Safely parses a list of Pydantic models from ADK state."""
    raw = state.get(key)
    if not raw or not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    parsed: list[ModelT] = []
    for item in raw:
        if isinstance(item, model_cls):
            parsed.append(item)
        elif isinstance(item, Mapping):
            try:
                parsed.append(model_cls.model_validate(dict(item)))
            except ValidationError as exc:
                logger.warning(
                    "Skipping invalid %s entry in state key '%s': %s",
                    model_cls.__name__,
                    key,
                    exc,
                )
    return parsed

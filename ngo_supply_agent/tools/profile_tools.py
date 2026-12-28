"""User-scoped NGO profile tools backed by ADK `user:` state and Memory Bank."""

from __future__ import annotations

from typing import Any

from google.adk.tools.tool_context import ToolContext

from ngo_supply_agent.context.state import StateKeys, read_model, serialize_model
from ngo_supply_agent.schemas.domain import NgoProfile, PriorityPreset
from ngo_supply_agent.schemas.envelopes import ToolErrorCode, ToolResponse


async def save_ngo_procurement_preferences(
    ngo_name: str,
    tool_context: ToolContext,
    default_location: str | None = None,
    min_trust_score: float | None = None,
    required_certifications: list[str] | None = None,
    preferred_currency: str = "USD",
    default_priority: str = "balanced",
) -> dict[str, Any]:
    """Saves durable NGO procurement preferences into `user:` scoped state.

    Preferences written under `user:` persist across sessions when deployed on
    Vertex AI Agent Runtime (`VertexAiSessionService`), and also flag
    `temp:memory_dirty` so long-term Memory Bank consolidates the update.

    Args:
        ngo_name: Name of the NGO (e.g., "Asha Relief Foundation").
        default_location: Default warehouse or relief base city/address.
        min_trust_score: Minimum acceptable vendor trust score (0-100).
        required_certifications: Default required certifications (e.g., `["WHO-GMP", "FSSAI"]`).
        preferred_currency: 3-letter ISO currency code (default `"USD"`).
        default_priority: Ranking preset (`balanced`, `lowest_cost`, `highest_trust`, `fastest_delivery`).

    Returns:
        Standardized envelope confirming the saved NGO profile.
    """
    cleaned_name = ngo_name.strip()
    if not cleaned_name:
        return ToolResponse.error(
            code=ToolErrorCode.INVALID_INPUT,
            message="ngo_name cannot be empty.",
            recovery_hint="Ask the user for the NGO's organization name.",
        )

    existing = read_model(tool_context.state, StateKeys.USER_NGO_PROFILE, NgoProfile)
    try:
        priority_enum = PriorityPreset(default_priority.strip().lower())
    except ValueError:
        priority_enum = (
            existing.default_priority if existing else PriorityPreset.BALANCED
        )

    trust = (
        min_trust_score
        if min_trust_score is not None
        else (existing.min_trust_score if existing else 75.0)
    )
    if not (0.0 <= trust <= 100.0):
        return ToolResponse.error(
            code=ToolErrorCode.INVALID_INPUT,
            message=f"min_trust_score must be in [0, 100], got {trust}.",
            recovery_hint="Provide a trust floor between 0 and 100.",
        )

    certs = (
        sorted({c.strip().upper() for c in required_certifications if c.strip()})
        if required_certifications is not None
        else (existing.required_certifications if existing else [])
    )

    profile = NgoProfile(
        ngo_name=cleaned_name,
        default_location=(
            default_location.strip()
            if default_location and default_location.strip()
            else (existing.default_location if existing else None)
        ),
        min_trust_score=trust,
        required_certifications=certs,
        preferred_currency=preferred_currency.strip().upper()[:3] or "USD",
        default_priority=priority_enum,
    )

    tool_context.state[StateKeys.USER_NGO_PROFILE] = serialize_model(profile)
    tool_context.state[StateKeys.TEMP_MEMORY_DIRTY] = True

    return ToolResponse.ok(
        data={
            "saved_profile": profile.model_dump(mode="json"),
            "scope": "user",
        }
    )


async def get_ngo_procurement_preferences(
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Retrieves the NGO's saved `user:` procurement preferences if configured.

    Returns:
        Standardized envelope containing the saved `NgoProfile` or `not_found`.
    """
    profile = read_model(tool_context.state, StateKeys.USER_NGO_PROFILE, NgoProfile)
    if profile is None:
        return ToolResponse.not_found(
            message="No saved NGO procurement preferences found for this user.",
            recovery_hint="Proceed with organization defaults or offer to save preferences.",
        )
    return ToolResponse.ok(data={"profile": profile.model_dump(mode="json")})

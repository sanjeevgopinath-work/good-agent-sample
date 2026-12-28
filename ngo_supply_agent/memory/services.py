"""Environment-aware ADK SessionService and MemoryService builders.

Automatically binds:
- Local dev / CI -> `InMemorySessionService` and `InMemoryMemoryService`
- Vertex AI Agent Runtime (`GOOGLE_CLOUD_AGENT_ENGINE_ID` set) ->
  `VertexAiSessionService` and `VertexAiMemoryBankService`
"""

from __future__ import annotations

import logging

from google.adk.memory import BaseMemoryService, InMemoryMemoryService
from google.adk.sessions import BaseSessionService, InMemorySessionService

from ngo_supply_agent.config import Settings, get_settings

logger = logging.getLogger(__name__)


def build_session_service(settings: Settings | None = None) -> BaseSessionService:
    """Creates the appropriate ADK SessionService for the active runtime."""
    cfg = settings or get_settings()
    if cfg.is_agent_runtime and cfg.google_cloud_project:
        from google.adk.sessions import VertexAiSessionService

        logger.info(
            "Binding VertexAiSessionService",
            extra={
                "project": cfg.google_cloud_project,
                "location": cfg.google_cloud_location,
                "agent_engine_id": cfg.agent_engine_id,
            },
        )
        return VertexAiSessionService(
            project=cfg.google_cloud_project,
            location=cfg.google_cloud_location,
            agent_engine_id=cfg.agent_engine_id,
        )
    logger.debug("Using InMemorySessionService for local/test execution.")
    return InMemorySessionService()


def build_memory_service(settings: Settings | None = None) -> BaseMemoryService:
    """Creates the appropriate ADK MemoryService (Memory Bank in Agent Runtime)."""
    cfg = settings or get_settings()
    if cfg.is_agent_runtime and cfg.google_cloud_project:
        from google.adk.memory import VertexAiMemoryBankService

        logger.info(
            "Binding VertexAiMemoryBankService",
            extra={
                "project": cfg.google_cloud_project,
                "location": cfg.google_cloud_location,
                "agent_engine_id": cfg.agent_engine_id,
            },
        )
        return VertexAiMemoryBankService(
            project=cfg.google_cloud_project,
            location=cfg.google_cloud_location,
            agent_engine_id=cfg.agent_engine_id,
        )
    logger.debug("Using InMemoryMemoryService for local/test execution.")
    return InMemoryMemoryService()

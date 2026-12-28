"""Typed runtime configuration for the NGO Supply Finder ADK agent.

All configuration is loaded from environment variables (with safe local
defaults) using Pydantic Settings so misconfiguration fails fast at startup.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings bound to environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # --- Deployment & Environment ---
    app_name: str = Field(default="ngo_supply_agent", alias="NGO_APP_NAME")
    environment: Literal["local", "staging", "prod"] = Field(
        default="local", alias="NGO_ENVIRONMENT"
    )
    google_cloud_project: str | None = Field(
        default=None, alias="GOOGLE_CLOUD_PROJECT"
    )
    google_cloud_location: str = Field(
        default="us-central1", alias="GOOGLE_CLOUD_LOCATION"
    )
    agent_engine_id: str | None = Field(
        default=None, alias="GOOGLE_CLOUD_AGENT_ENGINE_ID"
    )

    # --- Models ---
    agent_model: str = Field(default="gemini-2.5-flash", alias="NGO_AGENT_MODEL")
    intake_model: str = Field(default="gemini-2.5-flash", alias="NGO_AGENT_INTAKE_MODEL")

    # --- Data Backend Selection ---
    data_backend: Literal["mock", "gcp"] = Field(
        default="mock", alias="NGO_DATA_BACKEND"
    )

    # --- BigQuery Settings ---
    bq_project_id: str | None = Field(default=None, alias="NGO_BQ_PROJECT_ID")
    bq_dataset: str = Field(default="ngo_supply_registry", alias="NGO_BQ_DATASET")
    bq_max_bytes_billed: int = Field(
        default=104_857_600,  # 100 MiB cost guardrail
        ge=10_485_760,  # BigQuery minimum 10 MiB billing unit
        alias="NGO_BQ_MAX_BYTES_BILLED",
    )
    bq_query_timeout_seconds: float = Field(
        default=15.0, gt=0.0, le=120.0, alias="NGO_BQ_QUERY_TIMEOUT_SECONDS"
    )
    bq_max_results: int = Field(default=25, ge=1, le=100, alias="NGO_BQ_MAX_RESULTS")

    # --- Google Maps Platform Settings ---
    google_maps_api_key: SecretStr | None = Field(
        default=None, alias="GOOGLE_MAPS_API_KEY"
    )
    maps_timeout_seconds: float = Field(
        default=8.0, gt=0.0, le=60.0, alias="NGO_MAPS_TIMEOUT_SECONDS"
    )
    maps_max_retries: int = Field(default=3, ge=0, le=5, alias="NGO_MAPS_MAX_RETRIES")

    # --- Domain Guardrails & Policy Defaults ---
    default_min_trust_score: float = Field(
        default=75.0, ge=0.0, le=100.0, alias="NGO_DEFAULT_MIN_TRUST_SCORE"
    )
    default_search_radius_km: float = Field(
        default=50.0, gt=0.0, le=500.0, alias="NGO_DEFAULT_SEARCH_RADIUS_KM"
    )
    max_tool_calls_per_invocation: int = Field(
        default=20, ge=1, le=100, alias="NGO_MAX_TOOL_CALLS_PER_INVOCATION"
    )
    price_anomaly_discount_threshold_pct: float = Field(
        default=35.0,
        ge=5.0,
        le=90.0,
        alias="NGO_PRICE_ANOMALY_DISCOUNT_THRESHOLD_PCT",
    )

    # --- Context Compaction ---
    compaction_interval: int = Field(default=6, ge=2, alias="NGO_COMPACTION_INTERVAL")
    compaction_overlap_size: int = Field(
        default=2, ge=0, alias="NGO_COMPACTION_OVERLAP_SIZE"
    )

    # --- Observability ---
    log_level: str = Field(default="INFO", alias="NGO_LOG_LEVEL")
    log_json: bool = Field(default=True, alias="NGO_LOG_JSON")
    capture_message_content_in_spans: bool = Field(
        default=False, alias="ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"
    )

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if normalized not in allowed:
            raise ValueError(f"log_level must be one of {sorted(allowed)}, got {value!r}")
        return normalized

    @property
    def effective_bq_project(self) -> str:
        """Resolves BigQuery project ID, falling back to GOOGLE_CLOUD_PROJECT."""
        project = self.bq_project_id or self.google_cloud_project
        if not project:
            raise ValueError(
                "BigQuery project is not configured. Set NGO_BQ_PROJECT_ID or GOOGLE_CLOUD_PROJECT."
            )
        return project

    @property
    def is_agent_runtime(self) -> bool:
        """Returns True when running inside Vertex AI Agent Runtime / Agent Engine."""
        return bool(self.agent_engine_id)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Returns cached runtime settings."""
    return Settings()


def reset_settings_cache() -> None:
    """Clears the settings cache (primarily for tests)."""
    get_settings.cache_clear()

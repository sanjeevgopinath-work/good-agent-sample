"""Programmatic Vertex AI Agent Runtime (`AdkApp`) deployment & smoke-test CLI.

Supports two deployment workflows:
1. Recommended CLI path: `adk deploy agent_engine ngo_supply_agent --otel_to_cloud`
2. Programmatic CI/CD SDK path: `python -m deploy.agent_runtime deploy`

Note on Telemetry:
We intentionally omit the legacy `enable_tracing` boolean on `AdkApp` and instead
control OpenTelemetry Cloud Trace / Cloud Logging export via the modern platform
environment variable `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from ngo_supply_agent.agent import app as adk_app_definition
from ngo_supply_agent.config import get_settings
from ngo_supply_agent.memory.services import build_memory_service, build_session_service

logger = logging.getLogger("ngo_supply_agent.deploy")

_CONFIG_PATH = Path(__file__).resolve().parent.parent / ".agent_engine_config.json"


def build_agent_runtime_app() -> Any:
    """Wraps the ADK `App` in `AdkApp` for Vertex AI Agent Runtime hosting."""
    from vertexai.agent_engines import AdkApp

    return AdkApp(
        app=adk_app_definition,
        session_service_builder=build_session_service,
        memory_service_builder=build_memory_service,
    )


def _load_runtime_config(config_path: Path = _CONFIG_PATH) -> dict[str, Any]:
    if not config_path.is_file():
        return {}
    loaded: dict[str, Any] = json.loads(config_path.read_text(encoding="utf-8"))
    return loaded


def deploy_to_agent_runtime(
    *,
    project: str,
    location: str,
    staging_bucket: str | None = None,
    display_name: str | None = None,
    service_account: str | None = None,
    agent_engine_id: str | None = None,
    environment: str = "staging",
    bq_dataset: str = "ngo_supply_registry",
    maps_api_key_secret_env: str | None = None,
) -> str:
    """Creates or updates the NGO Supply Finder agent in Vertex AI Agent Runtime."""
    import vertexai
    from vertexai import agent_engines

    runtime_cfg = _load_runtime_config()
    resolved_display_name = (
        display_name
        or f"{runtime_cfg.get('display_name', 'ngo-supply-finder-agent')}-{environment}"
    )

    vertexai.init(
        project=project,
        location=location,
        staging_bucket=staging_bucket,
    )

    env_vars: dict[str, str] = dict(runtime_cfg.get("env_vars", {}))
    env_vars.update(
        {
            "GOOGLE_GENAI_USE_VERTEXAI": "1",
            "GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY": "true",
            "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS": "false",
            "NGO_ENVIRONMENT": environment,
            "NGO_DATA_BACKEND": "gcp",
            "NGO_BQ_PROJECT_ID": project,
            "NGO_BQ_DATASET": bq_dataset,
        }
    )
    if maps_api_key_secret_env:
        env_vars["GOOGLE_MAPS_API_KEY"] = maps_api_key_secret_env

    requirements = [
        "google-adk>=2.10.0,<3.0.0",
        "google-cloud-aiplatform[adk,agent_engines]>=2.2.0,<3.0.0",
        "google-cloud-bigquery>=3.27.0,<4.0.0",
        "google-genai>=2.34.0,<3.0.0",
        "httpx>=0.28.0,<1.0.0",
        "pydantic>=2.12.0,<3.0.0",
        "pydantic-settings>=2.7.0,<3.0.0",
        "opentelemetry-api>=1.39.0,<2.0.0",
        "opentelemetry-sdk>=1.39.0,<2.0.0",
    ]

    runtime_app = build_agent_runtime_app()
    deploy_kwargs: dict[str, Any] = {
        "agent_engine": runtime_app,
        "display_name": resolved_display_name,
        "description": runtime_cfg.get("description", "NGO Relief Supply Finder ADK Agent"),
        "requirements": requirements,
        "extra_packages": ["ngo_supply_agent"],
        "env_vars": env_vars,
    }
    if service_account:
        deploy_kwargs["service_account"] = service_account

    if agent_engine_id:
        resource_name = (
            agent_engine_id
            if agent_engine_id.startswith("projects/")
            else f"projects/{project}/locations/{location}/reasoningEngines/{agent_engine_id}"
        )
        remote = agent_engines.update(resource_name=resource_name, **deploy_kwargs)
    else:
        remote = agent_engines.create(**deploy_kwargs)

    logger.info("Agent Runtime deployment complete: %s", remote.resource_name)
    return str(remote.resource_name)


async def smoke_test_local(query: str) -> list[dict[str, Any]]:
    """Runs an in-process smoke test through `AdkApp.async_stream_query`."""
    runtime_app = build_agent_runtime_app()
    runtime_app.set_up()
    events: list[dict[str, Any]] = []
    async for event in runtime_app.async_stream_query(
        user_id="smoke-test-ngo",
        message=query,
    ):
        events.append(event)
    return events


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Deploy or smoke-test NGO Supply Finder on Vertex AI Agent Runtime."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    deploy_cmd = sub.add_parser("deploy", help="Create or update Agent Runtime instance.")
    deploy_cmd.add_argument(
        "--project", default=os.getenv("GOOGLE_CLOUD_PROJECT"), required=False
    )
    deploy_cmd.add_argument(
        "--location", default=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    )
    deploy_cmd.add_argument(
        "--staging-bucket", default=os.getenv("AGENT_RUNTIME_STAGING_BUCKET")
    )
    deploy_cmd.add_argument("--environment", default=os.getenv("NGO_ENVIRONMENT", "staging"))
    deploy_cmd.add_argument("--service-account", default=os.getenv("AGENT_RUNTIME_SA"))
    deploy_cmd.add_argument("--agent-engine-id", default=os.getenv("AGENT_ENGINE_ID"))
    deploy_cmd.add_argument(
        "--bq-dataset", default=os.getenv("NGO_BQ_DATASET", "ngo_supply_registry")
    )

    smoke_cmd = sub.add_parser("smoke-local", help="Run an offline local AdkApp smoke test.")
    smoke_cmd.add_argument(
        "--query",
        default="We need 200 medical kits and 300 dry ration packs near Whitefield, Bengaluru within 72 hours.",
    )

    args = parser.parse_args()
    if args.command == "deploy":
        if not args.project:
            raise SystemExit("ERROR: --project or GOOGLE_CLOUD_PROJECT must be set.")
        resource = deploy_to_agent_runtime(
            project=args.project,
            location=args.location,
            staging_bucket=args.staging_bucket,
            environment=args.environment,
            service_account=args.service_account,
            agent_engine_id=args.agent_engine_id,
            bq_dataset=args.bq_dataset,
            maps_api_key_secret_env=os.getenv("GOOGLE_MAPS_API_KEY"),
        )
        print(f"DEPLOYED_RESOURCE={resource}")
    elif args.command == "smoke-local":
        settings = get_settings()
        print(f"Running local AdkApp smoke test (backend={settings.data_backend})...")
        events = asyncio.run(smoke_test_local(args.query))
        print(f"Received {len(events)} streamed events.")


if __name__ == "__main__":
    main()

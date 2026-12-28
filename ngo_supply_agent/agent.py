"""ADK agent discovery entrypoint.

Exporting both `app` (an `App` instance with plugins and event compaction) and
`root_agent` enables seamless execution across:
- `adk web .`
- `adk run ngo_supply_agent`
- `adk eval ngo_supply_agent evals/ngo_sourcing.evalset.json`
- `adk deploy agent_engine ngo_supply_agent --otel_to_cloud`
- `python -m deploy.agent_runtime`
"""

from __future__ import annotations

from ngo_supply_agent.agents.pipeline import build_app
from ngo_supply_agent.config import get_settings
from ngo_supply_agent.observability.logging import configure_logging

_settings = get_settings()
configure_logging(
    level=_settings.log_level,
    json_output=_settings.log_json,
    project_id=_settings.google_cloud_project,
)

app = build_app(_settings)
root_agent = app.root_agent

__all__ = ["app", "root_agent"]

"""OpenTelemetry tracer and metric primitives aligned with GenAI conventions."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from opentelemetry import metrics, trace
from opentelemetry.trace import Span, Status, StatusCode

_INSTRUMENTATION_NAME = "ngo_supply_agent"
_INSTRUMENTATION_VERSION = "0.1.0"


def get_tracer() -> trace.Tracer:
    """Returns the OpenTelemetry tracer for custom NGO procurement spans."""
    return trace.get_tracer(_INSTRUMENTATION_NAME, _INSTRUMENTATION_VERSION)


def get_meter() -> metrics.Meter:
    """Returns the OpenTelemetry meter for custom tool/token/latency metrics."""
    return metrics.get_meter(_INSTRUMENTATION_NAME, _INSTRUMENTATION_VERSION)


@contextmanager
def traced_operation(
    name: str,
    *,
    attributes: Mapping[str, Any] | None = None,
) -> Iterator[Span]:
    """Opens a child OpenTelemetry span with safe scalar attribute coercion."""
    tracer = get_tracer()
    with tracer.start_as_current_span(name) as span:
        if attributes:
            for key, value in attributes.items():
                if isinstance(value, (bool, str, int, float)):
                    span.set_attribute(key, value)
                elif value is not None:
                    span.set_attribute(key, str(value))
        try:
            yield span
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            span.set_attribute("error.type", type(exc).__name__)
            raise

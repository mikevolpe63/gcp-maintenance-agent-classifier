"""OpenTelemetry distributed tracing configured for Google Cloud Trace and OTLP."""

from __future__ import annotations

from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings

_TRACING_CONFIGURED = False


def configure_tracing(settings: AgentSettings | None = None) -> TracerProvider:
    """Initialize OpenTelemetry TracerProvider linking spans end-to-end across agents and tools."""
    global _TRACING_CONFIGURED
    cfg = settings or get_settings()

    existing = trace.get_tracer_provider()
    if _TRACING_CONFIGURED and isinstance(existing, TracerProvider):
        return existing

    resource = Resource.create(
        {
            "service.name": cfg.otel_service_name,
            "service.version": "1.0.0",
            "deployment.environment": cfg.environment,
            "cloud.provider": "gcp",
            "cloud.region": cfg.google_cloud_location,
        }
    )
    provider = TracerProvider(resource=resource)

    if cfg.otel_exporter == "cloud_trace":
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            exporter = CloudTraceSpanExporter(project_id=cfg.google_cloud_project)
            provider.add_span_processor(BatchSpanProcessor(exporter))
        except Exception:
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif cfg.otel_exporter == "otlp" and cfg.otel_exporter_otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )

            exporter = OTLPSpanExporter(endpoint=cfg.otel_exporter_otlp_endpoint)
            provider.add_span_processor(BatchSpanProcessor(exporter))
        except Exception:
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif cfg.otel_exporter == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    trace.set_tracer_provider(provider)
    _TRACING_CONFIGURED = True
    return provider


def get_tracer(name: str = "gcp_maintenance_agent") -> trace.Tracer:
    """Return an OpenTelemetry tracer scoped to a component or module."""
    return trace.get_tracer(name)


def get_current_trace_context(project_id: str | None = None) -> dict[str, Any]:
    """Extract active OpenTelemetry trace/span identifiers formatted for Google Cloud Logging."""
    span = trace.get_current_span()
    span_context = span.get_span_context() if span else None
    if span_context is None or not span_context.is_valid:
        return {}

    trace_id_hex = f"{span_context.trace_id:032x}"
    span_id_hex = f"{span_context.span_id:016x}"
    proj = project_id or get_settings().google_cloud_project
    return {
        "trace_id": trace_id_hex,
        "span_id": span_id_hex,
        "logging.googleapis.com/trace": f"projects/{proj}/traces/{trace_id_hex}",
        "logging.googleapis.com/spanId": span_id_hex,
        "logging.googleapis.com/trace_sampled": bool(span_context.trace_flags.sampled),
    }

"""Structured JSON logging compatible with Google Cloud Logging and automatic PII redaction."""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings
from gcp_maintenance_agent.observability.tracing import get_current_trace_context
from gcp_maintenance_agent.security.pii_redactor import PiiRedactor

_LOGGING_CONFIGURED = False

_CLOUD_LOGGING_SEVERITY = {
    "debug": "DEBUG",
    "info": "INFO",
    "warning": "WARNING",
    "warn": "WARNING",
    "error": "ERROR",
    "critical": "CRITICAL",
}


def _add_cloud_logging_severity(
    _logger: Any,
    method_name: str,
    event_dict: dict[str, Any],
) -> dict[str, Any]:
    """Attach Cloud Logging-native `severity` alongside standard log level."""
    level = str(event_dict.get("level", method_name)).lower()
    event_dict["severity"] = _CLOUD_LOGGING_SEVERITY.get(level, "INFO")
    return event_dict


def _inject_otel_trace_context(
    _logger: Any,
    _method_name: str,
    event_dict: dict[str, Any],
) -> dict[str, Any]:
    """Correlate every JSON log line with the active OpenTelemetry span."""
    trace_fields = get_current_trace_context()
    if trace_fields:
        event_dict.update(trace_fields)
    return event_dict


def _make_pii_scrubbing_processor(redactor: PiiRedactor) -> Any:
    """Build a structlog processor that redacts PII and secrets from all log attributes."""

    def _scrub(
        _logger: Any,
        _method_name: str,
        event_dict: dict[str, Any],
    ) -> dict[str, Any]:
        return redactor.redact_structure(event_dict, use_dlp=False)

    return _scrub


def configure_logging(
    settings: AgentSettings | None = None,
    redactor: PiiRedactor | None = None,
    *,
    force: bool = False,
) -> None:
    """Configure structlog to emit PII-scrubbed, trace-correlated JSON logs to stdout."""
    global _LOGGING_CONFIGURED
    if _LOGGING_CONFIGURED and not force:
        return

    cfg = settings or get_settings()
    active_redactor = redactor or PiiRedactor(settings=cfg)

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=getattr(logging, cfg.log_level, logging.INFO),
        force=True,
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            _add_cloud_logging_severity,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _inject_otel_trace_context,
            _make_pii_scrubbing_processor(active_redactor),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(sort_keys=True),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, cfg.log_level, logging.INFO)
        ),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )
    _LOGGING_CONFIGURED = True


def get_logger(name: str = "gcp_maintenance_agent") -> Any:
    """Return a structured JSON logger bound with service metadata."""
    configure_logging()
    return structlog.get_logger(name).bind(service="gcp-maintenance-agent-classifier")

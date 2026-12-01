"""ADK BasePlugin for Intent-vs-Outcome structured logging, OTel spans, and payload compaction."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings
from gcp_maintenance_agent.observability.logging import get_logger
from gcp_maintenance_agent.observability.tracing import get_tracer
from gcp_maintenance_agent.security.pii_redactor import PiiRedactor

logger = get_logger(__name__)
tracer = get_tracer(__name__)

_HITL_TOOL_NAMES = frozenset(
    {
        "reschedule_gcp_maintenance_window",
        "trigger_on_demand_gcp_maintenance",
        "create_maintenance_remediation_ticket",
    }
)


@dataclass
class _InFlightAction:
    action_id: str
    started_at: float
    span: Any
    intended_summary: str


class ObservabilityAndAuditPlugin(BasePlugin):
    """Captures explicit Intent vs Outcome audit trails, OTel spans, and large-payload compaction."""

    def __init__(
        self,
        settings: AgentSettings | None = None,
        redactor: PiiRedactor | None = None,
    ) -> None:
        super().__init__(name="observability_and_audit_plugin")
        self._settings = settings or get_settings()
        self._redactor = redactor or PiiRedactor(settings=self._settings)
        self._inflight_tools: dict[str, _InFlightAction] = {}
        self._inflight_models: dict[str, _InFlightAction] = {}

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        """Record LLM inference intent and open a linked OpenTelemetry span."""
        action_id = uuid.uuid4().hex
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        invocation_id = getattr(callback_context, "invocation_id", action_id)
        model_name = getattr(llm_request, "model", "default")
        contents = getattr(llm_request, "contents", None) or []

        span = tracer.start_span(f"llm.generate.{agent_name}")
        span.set_attribute("agent.name", agent_name)
        span.set_attribute("llm.model", str(model_name))
        span.set_attribute("llm.input_messages", len(contents))
        span.set_attribute("audit.action_id", action_id)

        key = f"{invocation_id}:{agent_name}"
        self._inflight_models[key] = _InFlightAction(
            action_id=action_id,
            started_at=time.monotonic(),
            span=span,
            intended_summary=f"Generate response with model={model_name}",
        )

        logger.info(
            "llm_call_intent",
            event_type="agent_action_intent",
            action_category="llm_inference",
            action_id=action_id,
            agent_name=agent_name,
            invocation_id=invocation_id,
            intended_model=str(model_name),
            input_message_count=len(contents),
        )
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Record LLM inference outcome, token counts, and close the OpenTelemetry span."""
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        invocation_id = getattr(callback_context, "invocation_id", "")
        key = f"{invocation_id}:{agent_name}"
        inflight = self._inflight_models.pop(key, None)

        duration_ms = (
            round((time.monotonic() - inflight.started_at) * 1000.0, 2) if inflight else 0.0
        )
        usage = getattr(llm_response, "usage_metadata", None)
        prompt_tokens = getattr(usage, "prompt_token_count", None) if usage else None
        output_tokens = getattr(usage, "candidates_token_count", None) if usage else None
        cached_tokens = getattr(usage, "cached_content_token_count", None) if usage else None
        error_code = getattr(llm_response, "error_code", None)
        outcome_status = "error" if error_code else "success"

        if inflight and inflight.span is not None:
            inflight.span.set_attribute("llm.outcome_status", outcome_status)
            if prompt_tokens is not None:
                inflight.span.set_attribute("llm.usage.prompt_tokens", prompt_tokens)
            if output_tokens is not None:
                inflight.span.set_attribute("llm.usage.output_tokens", output_tokens)
            if cached_tokens is not None:
                inflight.span.set_attribute("llm.usage.cached_tokens", cached_tokens)
            inflight.span.end()

        logger.info(
            "llm_call_outcome",
            event_type="agent_action_outcome",
            action_category="llm_inference",
            action_id=inflight.action_id if inflight else "",
            agent_name=agent_name,
            invocation_id=invocation_id,
            outcome_status=outcome_status,
            intent_matched_outcome=(outcome_status == "success"),
            duration_ms=duration_ms,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
        )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Capture structured tool execution INTENT before the tool runs."""
        action_id = uuid.uuid4().hex
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        invocation_id = getattr(tool_context, "invocation_id", action_id)
        sanitized_args = self._redactor.redact_structure(tool_args, use_dlp=False)
        hitl_required = tool_name in _HITL_TOOL_NAMES

        span = tracer.start_span(f"tool.execute.{tool_name}")
        span.set_attribute("tool.name", tool_name)
        span.set_attribute("agent.name", agent_name)
        span.set_attribute("tool.hitl_required", hitl_required)
        span.set_attribute("audit.action_id", action_id)

        key = f"{invocation_id}:{tool_name}"
        self._inflight_tools[key] = _InFlightAction(
            action_id=action_id,
            started_at=time.monotonic(),
            span=span,
            intended_summary=f"Execute {tool_name}",
        )

        logger.info(
            "tool_execution_intent",
            event_type="agent_action_intent",
            action_category="tool_execution",
            action_id=action_id,
            agent_name=agent_name,
            invocation_id=invocation_id,
            tool_name=tool_name,
            hitl_required=hitl_required,
            intended_args=sanitized_args,
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Capture structured tool execution OUTCOME, close span, and compact oversized payloads."""
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        invocation_id = getattr(tool_context, "invocation_id", "")
        key = f"{invocation_id}:{tool_name}"
        inflight = self._inflight_tools.pop(key, None)

        duration_ms = (
            round((time.monotonic() - inflight.started_at) * 1000.0, 2) if inflight else 0.0
        )
        outcome_status = str(result.get("status", "unknown")) if isinstance(result, dict) else "success"
        intent_matched = outcome_status in ("success", "executed", "created", "dry_run_approved")

        if inflight and inflight.span is not None:
            inflight.span.set_attribute("tool.outcome_status", outcome_status)
            inflight.span.set_attribute("tool.intent_matched_outcome", intent_matched)
            inflight.span.end()

        logger.info(
            "tool_execution_outcome",
            event_type="agent_action_outcome",
            action_category="tool_execution",
            action_id=inflight.action_id if inflight else "",
            agent_name=agent_name,
            invocation_id=invocation_id,
            tool_name=tool_name,
            outcome_status=outcome_status,
            intent_matched_outcome=intent_matched,
            duration_ms=duration_ms,
            result_keys=sorted(result.keys()) if isinstance(result, dict) else [],
        )

        # Context bloat protection: compact oversized tool payloads before feeding back to LLM.
        if isinstance(result, dict):
            return self._compact_oversized_payload(tool_name, result, tool_context)
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Record failed tool outcome and close the active OpenTelemetry span."""
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        invocation_id = getattr(tool_context, "invocation_id", "")
        key = f"{invocation_id}:{tool_name}"
        inflight = self._inflight_tools.pop(key, None)
        duration_ms = (
            round((time.monotonic() - inflight.started_at) * 1000.0, 2) if inflight else 0.0
        )

        if inflight and inflight.span is not None:
            inflight.span.record_exception(error)
            inflight.span.set_attribute("tool.outcome_status", "exception")
            inflight.span.end()

        logger.error(
            "tool_execution_outcome_exception",
            event_type="agent_action_outcome",
            action_category="tool_execution",
            action_id=inflight.action_id if inflight else "",
            agent_name=agent_name,
            invocation_id=invocation_id,
            tool_name=tool_name,
            outcome_status="exception",
            intent_matched_outcome=False,
            duration_ms=duration_ms,
            error_type=type(error).__name__,
            error_message=str(error),
        )
        return None

    def _compact_oversized_payload(
        self,
        tool_name: str,
        result: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Trim huge organization-scale list responses and stash full copy in session state."""
        serialized = json.dumps(result, default=str)
        if len(serialized) <= self._settings.max_tool_response_chars:
            return None

        state = getattr(tool_context, "state", None)
        stash_key = f"compacted_payload:{tool_name}"
        if state is not None:
            try:
                state[stash_key] = result
            except Exception:
                pass

        compacted = dict(result)
        for list_field in ("projects", "events", "classified_events", "findings"):
            items = compacted.get(list_field)
            if isinstance(items, list) and len(items) > 25:
                compacted[list_field] = items[:25]
                compacted["compaction_notice"] = (
                    f"Truncated '{list_field}' from {len(items)} to top 25 highest-priority "
                    f"records to prevent context bloat; full payload stashed in state['{stash_key}']."
                )

        logger.info(
            "tool_payload_compacted",
            tool_name=tool_name,
            original_chars=len(serialized),
            compacted_chars=len(json.dumps(compacted, default=str)),
        )
        return compacted

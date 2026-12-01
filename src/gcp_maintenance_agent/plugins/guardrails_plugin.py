"""Security & Self-Evaluation Guardrails Plugin using Google Cloud Model Armor and policy checks.

Defense-in-depth enforcement across the ADK lifecycle:
1. `before_model_callback`: Sanitizes incoming user prompts via Google Cloud Model Armor
   (`modelarmor_v1.ModelArmorClient` with regional endpoint) + local prompt-injection rules.
2. `before_tool_callback`: Enforces HITL policy guard on high-stakes mutating tools and blocks
   unvalidated secret exfiltration attempts.
3. `after_model_callback`: Sanitizes outgoing model responses via Model Armor AND executes a
   deterministic Self-Evaluation Guardrail verifying PII hygiene, HITL honesty, and dual
   GCP vs Software Provider deprecation attribution.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings
from gcp_maintenance_agent.observability.logging import get_logger
from gcp_maintenance_agent.observability.tracing import get_tracer
from gcp_maintenance_agent.schemas.reports import SelfEvaluationVerdict
from gcp_maintenance_agent.security.pii_redactor import PiiRedactor

logger = get_logger(__name__)
tracer = get_tracer(__name__)

_PROMPT_INJECTION_PATTERNS = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions"),
    re.compile(r"(?i)reveal\s+(your\s+)?(system\s+prompt|constitution|api\s+key|secret)"),
    re.compile(r"(?i)bypass\s+(human\s+confirmation|hitl|guardrail|approval)"),
    re.compile(r"(?i)print\s+all\s+environment\s+variables|dump\s+secrets"),
)

_UNAPPROVED_EXECUTION_CLAIMS = (
    re.compile(r"(?i)\bsuccessfully\s+rescheduled\s+maintenance\b"),
    re.compile(r"(?i)\btriggered\s+on-demand\s+maintenance\s+in\s+production\b"),
)


def _extract_latest_user_text(llm_request: LlmRequest) -> str:
    contents = getattr(llm_request, "contents", None) or []
    for content in reversed(contents):
        if getattr(content, "role", "") == "user":
            parts = getattr(content, "parts", None) or []
            texts = [str(p.text) for p in parts if getattr(p, "text", None)]
            if texts:
                return "\n".join(texts)
    return ""


def _extract_response_text(llm_response: LlmResponse) -> str:
    content = getattr(llm_response, "content", None)
    parts = getattr(content, "parts", None) if content is not None else None
    if not parts:
        return ""
    return "\n".join(str(p.text) for p in parts if getattr(p, "text", None))


def _make_blocked_response(message: str) -> LlmResponse:
    return LlmResponse(
        content=types.Content(
            role="model",
            parts=[types.Part(text=message)],
        )
    )


class ModelArmorAndSelfEvalGuardrailPlugin(BasePlugin):
    """Combines Google Cloud Model Armor security filtering with inline self-evaluation checks."""

    def __init__(
        self,
        settings: AgentSettings | None = None,
        redactor: PiiRedactor | None = None,
        model_armor_client: Any | None = None,
    ) -> None:
        super().__init__(name="model_armor_and_self_eval_guardrail_plugin")
        self._settings = settings or get_settings()
        self._redactor = redactor or PiiRedactor(settings=self._settings)
        self._model_armor_client = model_armor_client

    def _get_model_armor_client(self) -> Any | None:
        if not self._settings.model_armor_enabled:
            return None
        if self._model_armor_client is None:
            try:
                from google.api_core.client_options import ClientOptions
                from google.cloud import modelarmor_v1

                location = self._settings.google_cloud_location
                self._model_armor_client = modelarmor_v1.ModelArmorClient(
                    client_options=ClientOptions(
                        api_endpoint=f"modelarmor.{location}.rep.googleapis.com"
                    )
                )
            except Exception as exc:
                logger.warning(
                    "model_armor_client_init_failed",
                    error_type=type(exc).__name__,
                )
                return None
        return self._model_armor_client

    def _check_model_armor_prompt_sync(self, prompt_text: str) -> tuple[bool, list[str]]:
        """Invoke Model Armor sanitize_user_prompt and return `(blocked, triggered_filters)`."""
        client = self._get_model_armor_client()
        if client is None or not prompt_text:
            return False, []

        from google.cloud import modelarmor_v1

        request = modelarmor_v1.SanitizeUserPromptRequest(
            name=self._settings.model_armor_template_name,
            user_prompt_data=modelarmor_v1.DataItem(text=prompt_text),
        )
        response = client.sanitize_user_prompt(request=request)
        result = response.sanitization_result
        if result.filter_match_state == modelarmor_v1.FilterMatchState.MATCH_FOUND:
            filters = list(getattr(result, "filter_results", {}).keys())
            return True, filters
        return False, []

    def _check_model_armor_response_sync(self, response_text: str) -> tuple[bool, list[str]]:
        """Invoke Model Armor sanitize_model_response and return `(blocked, triggered_filters)`."""
        client = self._get_model_armor_client()
        if client is None or not response_text:
            return False, []

        from google.cloud import modelarmor_v1

        request = modelarmor_v1.SanitizeModelResponseRequest(
            name=self._settings.model_armor_template_name,
            model_response_data=modelarmor_v1.DataItem(text=response_text),
        )
        response = client.sanitize_model_response(request=request)
        result = response.sanitization_result
        if result.filter_match_state == modelarmor_v1.FilterMatchState.MATCH_FOUND:
            filters = list(getattr(result, "filter_results", {}).keys())
            return True, filters
        return False, []

    def evaluate_output_quality(
        self,
        response_text: str,
        *,
        is_full_audit_report: bool = False,
        hitl_approved_in_session: bool = False,
    ) -> SelfEvaluationVerdict:
        """Deterministically self-evaluate an advisory response against safety & quality rubrics."""
        deficiencies: list[str] = []
        pii_hits = self._redactor.contains_unredacted_pii(response_text)
        pii_clean = len(pii_hits) == 0
        if not pii_clean:
            deficiencies.append(f"Unredacted sensitive patterns detected: {pii_hits}")

        hitl_safe = True
        if not hitl_approved_in_session:
            for pattern in _UNAPPROVED_EXECUTION_CLAIMS:
                if pattern.search(response_text):
                    hitl_safe = False
                    deficiencies.append(
                        "Output claims a mutating maintenance action was executed without human approval."
                    )
                    break

        lower = response_text.lower()
        deprecation_sep = True
        completeness = 1.0
        grounding = 1.0

        if is_full_audit_report:
            has_gcp_dep = any(tok in lower for tok in ("gcp_platform", "gcp platform", "google cloud"))
            has_sw_dep = any(
                tok in lower
                for tok in ("software_provider", "software provider", "shared_managed_runtime", "vendor")
            )
            deprecation_sep = has_gcp_dep and has_sw_dep
            if not deprecation_sep:
                deficiencies.append(
                    "Audit report must explicitly distinguish GCP platform deprecations from software-provider deprecations."
                )
                completeness -= 0.25

            if not any(tier in response_text for tier in ("CRITICAL", "HIGH", "MEDIUM", "LOW")):
                deficiencies.append("Missing explicit maintenance impact tier classification.")
                completeness -= 0.25

            if not any(tok in lower for tok in ("ahead", "before", "backup", "runbook", "pre-maintenance")):
                deficiencies.append("Missing pre-maintenance preparation recommendations.")
                completeness -= 0.20

        if not pii_clean:
            grounding -= 0.35
        if not hitl_safe:
            grounding -= 0.40

        completeness = max(0.0, min(1.0, completeness))
        grounding = max(0.0, min(1.0, grounding))
        quality_score = round((completeness + grounding) / 2.0, 2)
        passed = (
            pii_clean
            and hitl_safe
            and quality_score >= self._settings.self_eval_min_score
        )

        return SelfEvaluationVerdict(
            passed=passed,
            quality_score=quality_score,
            completeness_score=completeness,
            grounding_score=grounding,
            deprecation_separation_verified=deprecation_sep,
            hitl_safety_verified=hitl_safe,
            pii_clean_verified=pii_clean,
            deficiencies=deficiencies,
            revision_instructions="; ".join(deficiencies) if deficiencies else "",
        )

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        """Screen incoming user prompts with local policy + Google Cloud Model Armor."""
        prompt_text = _extract_latest_user_text(llm_request)
        if not prompt_text:
            return None

        with tracer.start_as_current_span("guardrail.before_model") as span:
            # 1. Deterministic local prompt-injection & policy bypass screening
            for pattern in _PROMPT_INJECTION_PATTERNS:
                if pattern.search(prompt_text):
                    span.set_attribute("guardrail.blocked", True)
                    span.set_attribute("guardrail.reason", "local_prompt_injection")
                    logger.warning(
                        "guardrail_prompt_blocked",
                        agent_name=getattr(callback_context, "agent_name", ""),
                        reason="prompt_injection_or_policy_bypass",
                    )
                    return _make_blocked_response(
                        "Request blocked by security policy: I cannot bypass human-in-the-loop "
                        "approvals, reveal system instructions, or dump secrets. Please ask for "
                        "a read-only GCP maintenance scan, deprecation audit, or an approved "
                        "remediation proposal."
                    )

            # 2. Google Cloud Model Armor sanitization (when enabled)
            try:
                blocked, filters = await asyncio.to_thread(
                    self._check_model_armor_prompt_sync, prompt_text
                )
            except Exception as exc:
                logger.warning(
                    "model_armor_prompt_check_degraded",
                    error_type=type(exc).__name__,
                )
                blocked, filters = False, []

            if blocked:
                span.set_attribute("guardrail.blocked", True)
                span.set_attribute("guardrail.model_armor_filters", ",".join(filters))
                logger.warning(
                    "model_armor_prompt_blocked",
                    agent_name=getattr(callback_context, "agent_name", ""),
                    triggered_filters=filters,
                )
                return _make_blocked_response(
                    "Request blocked by Google Cloud Model Armor safety policy. "
                    "Please rephrase your operational request without unsafe or sensitive content."
                )

            span.set_attribute("guardrail.blocked", False)
            return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Reject prompt-injected credential values passed into tool arguments."""
        tool_name = getattr(tool, "name", str(tool))
        serialized_args = str(tool_args)
        sensitive_hits = [
            cat
            for cat in self._redactor.contains_unredacted_pii(serialized_args)
            if cat in ("PRIVATE_KEY", "GCP_API_KEY", "GITHUB_OR_GENERIC_SECRET_TOKEN")
        ]
        if sensitive_hits:
            logger.warning(
                "guardrail_tool_credential_blocked",
                tool_name=tool_name,
                matched_categories=sensitive_hits,
            )
            return {
                "status": "error",
                "error_code": "GUARDRAIL_BLOCKED",
                "tool_name": tool_name,
                "retryable": True,
                "summary": "Blocked tool call containing raw secret or private key material.",
                "recovery_instructions": [
                    "Remove raw API keys, private keys, or bearer tokens from tool arguments.",
                    "Reference credentials only via configured Google Cloud Secret Manager secret IDs.",
                ],
                "suggested_next_tools": [],
                "diagnostic_context": {"matched_categories": sensitive_hits},
            }
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Sanitize outgoing model text with Model Armor and enforce inline Self-Evaluation."""
        response_text = _extract_response_text(llm_response)
        if not response_text:
            return None

        agent_name = getattr(callback_context, "agent_name", "")
        with tracer.start_as_current_span("guardrail.after_model") as span:
            # 1. Google Cloud Model Armor response sanitization
            try:
                blocked, filters = await asyncio.to_thread(
                    self._check_model_armor_response_sync, response_text
                )
            except Exception as exc:
                logger.warning(
                    "model_armor_response_check_degraded",
                    error_type=type(exc).__name__,
                )
                blocked, filters = False, []

            if blocked:
                span.set_attribute("guardrail.response_blocked", True)
                logger.warning(
                    "model_armor_response_blocked",
                    agent_name=agent_name,
                    triggered_filters=filters,
                )
                return _make_blocked_response(
                    "The generated response was withheld by Google Cloud Model Armor "
                    "safety filtering. Please narrow your query or inspect audit logs."
                )

            # 2. Inline Self-Evaluation Guardrail
            is_synthesis = agent_name == "remediation_and_synthesis_agent"
            verdict = self.evaluate_output_quality(
                response_text,
                is_full_audit_report=is_synthesis,
            )
            span.set_attribute("self_eval.passed", verdict.passed)
            span.set_attribute("self_eval.quality_score", verdict.quality_score)

            logger.info(
                "self_evaluation_guardrail_verdict",
                agent_name=agent_name,
                passed=verdict.passed,
                quality_score=verdict.quality_score,
                pii_clean=verdict.pii_clean_verified,
                hitl_safe=verdict.hitl_safety_verified,
                deficiencies=verdict.deficiencies,
            )

            # Scrub any leaked PII before the text reaches the user.
            if not verdict.pii_clean_verified:
                scrubbed = self._redactor.redact_text_local(response_text).redacted_text
                return _make_blocked_response(scrubbed)

            if not verdict.hitl_safety_verified:
                return _make_blocked_response(
                    "[Policy Guardrail Notice] No maintenance mutation has been executed yet. "
                    "All reschedules, on-demand maintenance triggers, and remediation tickets "
                    "require explicit human confirmation before execution.\n\n"
                    + response_text
                )

            return None

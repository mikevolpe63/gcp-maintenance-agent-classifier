"""Strict Pydantic input/output validation and guided error-recovery helpers for tools."""

from __future__ import annotations

from typing import Any, TypeVar

from pydantic import ValidationError

from gcp_maintenance_agent.schemas.common import ErrorCode, StrictSchema, ToolErrorResponse
from gcp_maintenance_agent.security.secret_manager import SecretAccessError
from gcp_maintenance_agent.services.gcp_clients import GcpApiError

TModel = TypeVar("TModel", bound=StrictSchema)


def validate_tool_input(
    model_cls: type[TModel],
    payload: dict[str, Any],
    *,
    tool_name: str,
) -> tuple[TModel | None, dict[str, Any] | None]:
    """Validate raw tool arguments against a strict Pydantic schema.

    Returns ``(validated_model, None)`` on success or ``(None, error_dict)`` containing
    structured recovery instructions when validation fails.
    """
    try:
        return model_cls.model_validate(payload), None
    except ValidationError as exc:
        field_issues = [
            f"{'.'.join(str(loc) for loc in err['loc'])}: {err['msg']}"
            for err in exc.errors()
        ]
        error = ToolErrorResponse(
            error_code=ErrorCode.INVALID_INPUT,
            tool_name=tool_name,
            retryable=True,
            summary=f"Input schema validation failed for '{tool_name}'.",
            recovery_instructions=[
                "Inspect the invalid fields listed in diagnostic_context.validation_errors.",
                "Correct argument formatting (e.g., numeric organization_id, RFC 3339 UTC timestamps, lowercase GCP project_id) and retry the tool call.",
                "Do not pass undocumented or extra parameters because strict schema validation rejects unknown keys.",
            ],
            suggested_next_tools=[tool_name],
            diagnostic_context={
                "validation_errors": field_issues,
                "expected_schema_title": model_cls.__name__,
            },
        )
        return None, error.model_dump(mode="json")


def build_guided_error(
    exc: Exception,
    *,
    tool_name: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Translate runtime or GCP API exceptions into actionable LLM recovery instructions."""
    diag = dict(context or {})

    if isinstance(exc, GcpApiError):
        code = (
            ErrorCode(exc.code)
            if exc.code in ErrorCode._value2member_map_
            else ErrorCode.INTERNAL_ERROR
        )
        instructions: list[str] = []
        next_tools: list[str] = []
        if code == ErrorCode.API_NOT_ENABLED and exc.missing_api:
            instructions.extend(
                [
                    f"Inform the operator that '{exc.missing_api}' is disabled in the affected project(s).",
                    f"Provide the enablement command: `gcloud services enable {exc.missing_api} --project=<PROJECT_ID>`.",
                    "Continue the audit for all remaining projects and clearly list skipped projects in the final report.",
                ]
            )
            diag["missing_api"] = exc.missing_api
        elif code == ErrorCode.PERMISSION_DENIED:
            role_hint = exc.required_role or "appropriate read-only viewer IAM role"
            instructions.extend(
                [
                    f"Verify the agent service account holds `{role_hint}` at the organization or folder scope.",
                    "Do not fabricate missing data; report the permission boundary explicitly to the operator.",
                    "Fall back to scanning individually authorized project IDs if organization-level listing is restricted.",
                ]
            )
            diag["required_role"] = role_hint
            if tool_name == "discover_gcp_organization_projects":
                next_tools.append("fetch_project_upcoming_maintenances")
        elif code in (ErrorCode.RATE_LIMITED, ErrorCode.UPSTREAM_TIMEOUT):
            instructions.extend(
                [
                    "Upstream GCP API experienced transient throttling or timeout.",
                    "Retry with a smaller batch of project_ids (e.g., 10-25 projects per call).",
                ]
            )
            next_tools.append(tool_name)
        else:
            instructions.append(
                "Report the diagnostic context clearly to the operator and continue with unaffected audit dimensions."
            )

        return ToolErrorResponse(
            error_code=code,
            tool_name=tool_name,
            retryable=exc.retryable,
            summary=str(exc),
            recovery_instructions=instructions,
            suggested_next_tools=next_tools,
            diagnostic_context=diag,
        ).model_dump(mode="json")

    if isinstance(exc, SecretAccessError):
        return ToolErrorResponse(
            error_code=ErrorCode.SECRET_UNAVAILABLE,
            tool_name=tool_name,
            retryable=False,
            summary=str(exc),
            recovery_instructions=[
                f"Verify that Secret Manager secret '{exc.secret_id}' exists and has an enabled version.",
                "Confirm the runtime service account holds 'roles/secretmanager.secretAccessor'.",
                "Offer the structured remediation plan directly in chat so the operator can file the ticket manually.",
            ],
            suggested_next_tools=["generate_pre_maintenance_runbook"],
            diagnostic_context={**diag, "secret_id": exc.secret_id},
        ).model_dump(mode="json")

    return ToolErrorResponse(
        error_code=ErrorCode.INTERNAL_ERROR,
        tool_name=tool_name,
        retryable=False,
        summary=f"Unexpected {type(exc).__name__} in '{tool_name}': {exc}",
        recovery_instructions=[
            "Do not retry identically without changing inputs.",
            "Report the tool error summary to the operator and continue summarizing data gathered from other successful tools.",
        ],
        suggested_next_tools=[],
        diagnostic_context={**diag, "exception_type": type(exc).__name__},
    ).model_dump(mode="json")

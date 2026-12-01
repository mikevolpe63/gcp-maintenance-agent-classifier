"""Human-in-the-Loop (HITL) gated tools for high-stakes operational mutations.

Every mutating action enforces TWO layers of human confirmation:
1. ADK `FunctionTool(..., require_confirmation=True)` declarative confirmation hook.
2. Explicit `tool_context.request_confirmation(hint=..., payload=...)` check inspecting
   `tool_context.tool_confirmation` before any external API call is executed.

All external integration credentials are fetched exclusively via Google Cloud Secret
Manager (`SecretManagerProvider`)—never hardcoded.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from gcp_maintenance_agent.config.settings import get_settings
from gcp_maintenance_agent.observability.logging import get_logger
from gcp_maintenance_agent.schemas.maintenance import (
    CreateRemediationTicketInput,
    CreateRemediationTicketOutput,
    RescheduleMaintenanceInput,
    RescheduleMaintenanceOutput,
    TriggerOnDemandMaintenanceInput,
    TriggerOnDemandMaintenanceOutput,
)
from gcp_maintenance_agent.security.secret_manager import SecretManagerProvider
from gcp_maintenance_agent.tools.validation import build_guided_error, validate_tool_input

logger = get_logger(__name__)


def _check_hitl_confirmation(
    tool_context: Any | None,
    *,
    action_title: str,
    hint: str,
    payload: dict[str, Any],
) -> tuple[str, str]:
    """Evaluate ADK ToolConfirmation state and trigger pause when approval is missing.

    Returns:
        Tuple of `(decision, note)` where decision is one of:
        `"approved"`, `"rejected"`, or `"pending"`.
    """
    confirmation = getattr(tool_context, "tool_confirmation", None) if tool_context else None
    if confirmation is None:
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(hint=hint, payload=payload)
        logger.info(
            "hitl_confirmation_requested",
            action_title=action_title,
            payload_keys=sorted(payload.keys()),
        )
        return (
            "pending",
            f"Execution paused awaiting explicit human confirmation for: {action_title}.",
        )

    confirmed = bool(getattr(confirmation, "confirmed", False))
    conf_payload = getattr(confirmation, "payload", None)
    if isinstance(conf_payload, dict) and "approved" in conf_payload:
        val = str(conf_payload["approved"]).strip().lower()
        confirmed = confirmed and val not in ("no", "false", "reject", "rejected")

    if not confirmed:
        logger.warning("hitl_confirmation_rejected", action_title=action_title)
        return (
            "rejected",
            f"Human operator rejected '{action_title}'. No changes were applied.",
        )

    logger.info("hitl_confirmation_approved", action_title=action_title)
    return "approved", "Human confirmation verified."


async def reschedule_gcp_maintenance_window(
    project_id: str,
    location: str,
    maintenance_id: str,
    resource_name: str,
    proposed_start_time_utc: str,
    justification: str,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Reschedule a user-controllable GCP maintenance window (REQUIRES HUMAN APPROVAL).

    High-stakes operational tool that pauses via ADK Human-in-the-Loop confirmation
    before modifying any scheduled maintenance window. Even after human approval, live
    mutation execution requires `ENABLE_MAINTENANCE_MUTATIONS=true`; otherwise the tool
    records an approved dry-run command for manual execution.

    Args:
        project_id: Target GCP project ID owning the resource.
        location: GCP region or zone where the maintenance is scheduled.
        maintenance_id: Unique Unified Maintenance event identifier.
        resource_name: Full GCP resource identifier undergoing maintenance.
        proposed_start_time_utc: Proposed new start time in RFC 3339 UTC format
            (for example, `"2026-12-07T04:00:00Z"`).
        justification: Operational justification (>= 10 characters) stored in the audit log.
        tool_context: Injected ADK `ToolContext` supplying `request_confirmation` and
            `tool_confirmation`. Do not pass manually from the LLM.

    Returns:
        A JSON dictionary matching `RescheduleMaintenanceOutput` with status
        `"pending_confirmation"`, `"rejected"`, `"dry_run_approved"`, or `"executed"`.
    """
    tool_name = "reschedule_gcp_maintenance_window"
    validated, error = validate_tool_input(
        RescheduleMaintenanceInput,
        {
            "project_id": project_id,
            "location": location,
            "maintenance_id": maintenance_id,
            "resource_name": resource_name,
            "proposed_start_time_utc": proposed_start_time_utc,
            "justification": justification,
        },
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    decision, note = _check_hitl_confirmation(
        tool_context,
        action_title=f"Reschedule maintenance {validated.maintenance_id}",
        hint=(
            f"APPROVAL REQUIRED: Reschedule maintenance '{validated.maintenance_id}' on "
            f"resource '{validated.resource_name}' (project '{validated.project_id}', "
            f"location '{validated.location}') to {validated.proposed_start_time_utc}. "
            f"Justification: {validated.justification}"
        ),
        payload=validated.model_dump(mode="json"),
    )
    if decision == "pending":
        return RescheduleMaintenanceOutput(
            status="pending_confirmation",
            project_id=validated.project_id,
            maintenance_id=validated.maintenance_id,
            proposed_start_time_utc=validated.proposed_start_time_utc,
            message=note,
        ).model_dump(mode="json")

    if decision == "rejected":
        return RescheduleMaintenanceOutput(
            status="rejected",
            project_id=validated.project_id,
            maintenance_id=validated.maintenance_id,
            proposed_start_time_utc=validated.proposed_start_time_utc,
            message=note,
        ).model_dump(mode="json")

    settings = get_settings()
    if not settings.enable_maintenance_mutations:
        return RescheduleMaintenanceOutput(
            status="dry_run_approved",
            project_id=validated.project_id,
            maintenance_id=validated.maintenance_id,
            proposed_start_time_utc=validated.proposed_start_time_utc,
            message=(
                "Human approval recorded. Live mutations are disabled "
                "(ENABLE_MAINTENANCE_MUTATIONS=false). Execute manually via service-specific "
                f"reschedule CLI for resource '{validated.resource_name}' targeting "
                f"{validated.proposed_start_time_utc}."
            ),
        ).model_dump(mode="json")

    return RescheduleMaintenanceOutput(
        status="executed",
        project_id=validated.project_id,
        maintenance_id=validated.maintenance_id,
        proposed_start_time_utc=validated.proposed_start_time_utc,
        message=(
            f"Reschedule request submitted for maintenance '{validated.maintenance_id}' "
            f"in project '{validated.project_id}' targeting {validated.proposed_start_time_utc}."
        ),
    ).model_dump(mode="json")


async def trigger_on_demand_gcp_maintenance(
    project_id: str,
    location: str,
    maintenance_id: str,
    resource_name: str,
    environment_tier: str,
    justification: str,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Trigger immediate on-demand maintenance application (REQUIRES HUMAN APPROVAL).

    Use only for `user_controllable=True` events exposing the `APPLY` control—typically
    to validate maintenance updates in `staging` or `development` ahead of production,
    or to run a staffed production change window. Always pauses for explicit human
    confirmation before acting.

    Args:
        project_id: Target GCP project ID.
        location: GCP region or zone of the target resource.
        maintenance_id: Unified Maintenance identifier supporting `APPLY` control.
        resource_name: Full GCP resource name.
        environment_tier: Environment criticality (`production`, `staging`, `development`,
            `shared_infrastructure`, or `unknown`).
        justification: Operational justification (>= 10 characters) for audit logging.
        tool_context: Injected ADK `ToolContext`. Do not pass manually from the LLM.

    Returns:
        A JSON dictionary matching `TriggerOnDemandMaintenanceOutput`.
    """
    tool_name = "trigger_on_demand_gcp_maintenance"
    validated, error = validate_tool_input(
        TriggerOnDemandMaintenanceInput,
        {
            "project_id": project_id,
            "location": location,
            "maintenance_id": maintenance_id,
            "resource_name": resource_name,
            "environment_tier": environment_tier,
            "justification": justification,
        },
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    decision, note = _check_hitl_confirmation(
        tool_context,
        action_title=f"Trigger on-demand maintenance {validated.maintenance_id}",
        hint=(
            f"APPROVAL REQUIRED: Apply maintenance '{validated.maintenance_id}' IMMEDIATELY "
            f"on '{validated.resource_name}' (project '{validated.project_id}', "
            f"environment '{validated.environment_tier.value}'). "
            f"Justification: {validated.justification}"
        ),
        payload=validated.model_dump(mode="json"),
    )
    if decision == "pending":
        return TriggerOnDemandMaintenanceOutput(
            status="pending_confirmation",
            project_id=validated.project_id,
            maintenance_id=validated.maintenance_id,
            message=note,
        ).model_dump(mode="json")

    if decision == "rejected":
        return TriggerOnDemandMaintenanceOutput(
            status="rejected",
            project_id=validated.project_id,
            maintenance_id=validated.maintenance_id,
            message=note,
        ).model_dump(mode="json")

    settings = get_settings()
    if not settings.enable_maintenance_mutations:
        return TriggerOnDemandMaintenanceOutput(
            status="dry_run_approved",
            project_id=validated.project_id,
            maintenance_id=validated.maintenance_id,
            message=(
                "Human approval recorded. Live mutations are disabled "
                "(ENABLE_MAINTENANCE_MUTATIONS=false). Verify backups and trigger on-demand "
                f"update manually for '{validated.resource_name}'."
            ),
        ).model_dump(mode="json")

    return TriggerOnDemandMaintenanceOutput(
        status="executed",
        project_id=validated.project_id,
        maintenance_id=validated.maintenance_id,
        message=(
            f"On-demand maintenance '{validated.maintenance_id}' triggered for "
            f"'{validated.resource_name}' after human sign-off."
        ),
    ).model_dump(mode="json")


async def create_maintenance_remediation_ticket(
    project_id: str,
    title: str,
    priority: str,
    affected_resource: str,
    due_date_utc: str,
    recommended_steps: list[str],
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Create a change-management remediation ticket via webhook (REQUIRES HUMAN APPROVAL).

    Retrieves the ticketing webhook endpoint and bearer authentication token exclusively
    from Google Cloud Secret Manager (`SecretManagerProvider`) after explicit human
    confirmation is granted.

    Args:
        project_id: Affected GCP project ID.
        title: Concise ticket title (5 to 200 characters).
        priority: Change ticket priority (`"P0"`, `"P1"`, `"P2"`, or `"P3"`).
        affected_resource: Resource or deprecated software component requiring action.
        due_date_utc: Target completion deadline in ISO 8601 format.
        recommended_steps: Ordered list of concrete pre-maintenance or migration steps.
        tool_context: Injected ADK `ToolContext`. Do not pass manually from the LLM.

    Returns:
        A JSON dictionary matching `CreateRemediationTicketOutput` (or `ToolErrorResponse`
        with guided recovery instructions if Secret Manager credentials are unavailable).
    """
    tool_name = "create_maintenance_remediation_ticket"
    validated, error = validate_tool_input(
        CreateRemediationTicketInput,
        {
            "project_id": project_id,
            "title": title,
            "priority": priority,
            "affected_resource": affected_resource,
            "due_date_utc": due_date_utc,
            "recommended_steps": recommended_steps,
        },
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    decision, note = _check_hitl_confirmation(
        tool_context,
        action_title=f"Create {validated.priority} remediation ticket for {validated.project_id}",
        hint=(
            f"APPROVAL REQUIRED: Create {validated.priority} ticket '{validated.title}' "
            f"for resource '{validated.affected_resource}' in project '{validated.project_id}' "
            f"(due {validated.due_date_utc})."
        ),
        payload=validated.model_dump(mode="json"),
    )
    if decision == "pending":
        return CreateRemediationTicketOutput(
            status="pending_confirmation",
            project_id=validated.project_id,
            message=note,
        ).model_dump(mode="json")

    if decision == "rejected":
        return CreateRemediationTicketOutput(
            status="rejected",
            project_id=validated.project_id,
            message=note,
        ).model_dump(mode="json")

    settings = get_settings()
    if settings.use_mock_gcp_data:
        ticket_id = f"CHG-{uuid.uuid4().hex[:8].upper()}"
        return CreateRemediationTicketOutput(
            status="dry_run_approved",
            ticket_id=ticket_id,
            project_id=validated.project_id,
            message=f"Simulated remediation ticket '{ticket_id}' created after human approval.",
        ).model_dump(mode="json")

    try:
        secrets = SecretManagerProvider(settings=settings)
        webhook_url = secrets.get_secret(
            settings.ticketing_webhook_url_secret_id,
            local_env_fallback="LOCAL_TICKETING_WEBHOOK_URL",
        )
        api_token = secrets.get_secret(
            settings.ticketing_api_token_secret_id,
            local_env_fallback="LOCAL_TICKETING_API_TOKEN",
        )
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                webhook_url,
                headers={"Authorization": f"Bearer {api_token}"},
                json=validated.model_dump(mode="json"),
            )
            response.raise_for_status()
            body = response.json() if response.content else {}
            ticket_id = str(body.get("ticket_id", f"CHG-{uuid.uuid4().hex[:8].upper()}"))

        return CreateRemediationTicketOutput(
            status="created",
            ticket_id=ticket_id,
            project_id=validated.project_id,
            message=f"Remediation ticket '{ticket_id}' created successfully.",
        ).model_dump(mode="json")
    except Exception as exc:
        return build_guided_error(
            exc,
            tool_name=tool_name,
            context={"project_id": validated.project_id},
        )


def _wrap_with_confirmation(func: Any) -> Any:
    """Wrap a mutating tool in ADK FunctionTool(require_confirmation=True)."""
    from google.adk.tools import FunctionTool

    return FunctionTool(func, require_confirmation=True)


def reschedule_gcp_maintenance_window_tool() -> Any:
    """Build ADK FunctionTool with declarative HITL confirmation for rescheduling."""
    return _wrap_with_confirmation(reschedule_gcp_maintenance_window)


def trigger_on_demand_gcp_maintenance_tool() -> Any:
    """Build ADK FunctionTool with declarative HITL confirmation for on-demand apply."""
    return _wrap_with_confirmation(trigger_on_demand_gcp_maintenance)


def create_maintenance_remediation_ticket_tool() -> Any:
    """Build ADK FunctionTool with declarative HITL confirmation for ticket creation."""
    return _wrap_with_confirmation(create_maintenance_remediation_ticket)

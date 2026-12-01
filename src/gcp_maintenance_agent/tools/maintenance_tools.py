"""Maintenance discovery, impact classification, and pre-maintenance runbook tools."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from gcp_maintenance_agent.schemas.maintenance import (
    ClassifyMaintenanceBatchInput,
    ClassifyMaintenanceBatchOutput,
    FetchOrgServiceHealthInput,
    FetchOrgServiceHealthOutput,
    FetchProjectMaintenanceInput,
    FetchProjectMaintenanceOutput,
    GenerateRunbookInput,
    GenerateRunbookOutput,
)
from gcp_maintenance_agent.services.gcp_clients import GcpOrganizationGateway
from gcp_maintenance_agent.services.impact_classifier import (
    build_pre_maintenance_runbook,
    classify_maintenance_events,
)
from gcp_maintenance_agent.tools.validation import build_guided_error, validate_tool_input


def _within_lookahead(
    scheduled_start_iso: str,
    lookahead_days: int,
    *,
    reference_utc_iso: str = "",
) -> bool:
    try:
        normalized = scheduled_start_iso.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        start_dt = datetime.fromisoformat(normalized)
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        if reference_utc_iso:
            ref_norm = reference_utc_iso.strip()
            if ref_norm.endswith("Z"):
                ref_norm = ref_norm[:-1] + "+00:00"
            anchor = datetime.fromisoformat(ref_norm)
            if anchor.tzinfo is None:
                anchor = anchor.replace(tzinfo=timezone.utc)
        else:
            anchor = datetime.now(timezone.utc)
        cutoff = anchor + timedelta(days=lookahead_days)
        return start_dt <= cutoff
    except ValueError:
        return True


async def fetch_project_upcoming_maintenances(
    project_ids: list[str],
    lookahead_days: int = 90,
    project_environments: dict[str, str] | None = None,
    reference_utc_iso: str = "",
) -> dict[str, Any]:
    """Fetch upcoming scheduled maintenance events across a list of GCP projects.

    Loops concurrently (bounded by `MAX_CONCURRENT_PROJECTS`) over every supplied GCP
    project and queries the Google Cloud Unified Maintenance API
    (`maintenance.googleapis.com`, parent `projects/{project_id}/locations/-`).
    Non-fatal per-project permission or disabled-API warnings are collected in
    `project_errors` so a single misconfigured project never aborts an organization scan.

    IAM Prerequisites:
        Requires `roles/maintenance.viewer` across target projects or organization.

    Args:
        project_ids: Non-empty list of active GCP project IDs (1 to 500 projects)
            typically obtained from `discover_gcp_organization_projects`.
        lookahead_days: Maximum horizon in days (1 to 365, default 90) for filtering
            upcoming scheduled maintenance windows.
        project_environments: Optional mapping of `project_id -> environment_tier`
            (`production`, `staging`, `development`, `shared_infrastructure`, `unknown`)
            to preserve accurate environment criticality for downstream impact scoring.
        reference_utc_iso: Optional RFC 3339 UTC timestamp used as the lookahead anchor
            for deterministic tests (defaults to current UTC time).

    Returns:
        A JSON dictionary matching `FetchProjectMaintenanceOutput` with:
        - `projects_scanned`, `projects_with_events`, `total_events`
        - `events`: Normalized `RawMaintenanceEvent` list ready for
          `classify_maintenance_impact_batch`.
        - `project_errors`: Map of `project_id -> warning` for skipped projects.
    """
    tool_name = "fetch_project_upcoming_maintenances"
    validated, error = validate_tool_input(
        FetchProjectMaintenanceInput,
        {
            "project_ids": project_ids,
            "lookahead_days": lookahead_days,
            "project_environments": project_environments or {},
            "reference_utc_iso": reference_utc_iso,
        },
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    try:
        from gcp_maintenance_agent.config.settings import get_settings

        settings = get_settings()
        gateway = GcpOrganizationGateway(settings=settings)
        raw_events, project_errors = await gateway.fetch_project_maintenances(
            validated.project_ids,
            project_environments=validated.project_environments,
        )
        anchor_iso = validated.reference_utc_iso
        if not anchor_iso and settings.use_mock_gcp_data:
            anchor_iso = "2026-12-01T00:00:00Z"
        filtered = [
            ev
            for ev in raw_events
            if _within_lookahead(
                ev.scheduled_start_time,
                validated.lookahead_days,
                reference_utc_iso=anchor_iso,
            )
        ]
        projects_with_events = len({ev.project_id for ev in filtered})
        output = FetchProjectMaintenanceOutput(
            projects_scanned=len(validated.project_ids),
            projects_with_events=projects_with_events,
            total_events=len(filtered),
            events=filtered,
            project_errors=project_errors,
        )
        return output.model_dump(mode="json")
    except Exception as exc:
        return build_guided_error(
            exc,
            tool_name=tool_name,
            context={"project_count": len(validated.project_ids)},
        )


async def fetch_organization_service_health_events(
    organization_id: str,
    include_incidents: bool = True,
) -> dict[str, Any]:
    """Query organization-wide Personalized Service Health planned maintenance & incidents.

    Calls the Google Cloud Service Health API (`servicehealth.googleapis.com`) endpoint
    `organizations/{organization_id}/locations/global/organizationEvents` to retrieve
    cross-project planned infrastructure maintenance notices and active incidents that
    complement resource-level Unified Maintenance API schedules.

    IAM Prerequisites:
        Requires `roles/servicehealth.viewer` at the organization level.

    Args:
        organization_id: Numeric Google Cloud Organization ID (6 to 20 digits, without
            the `"organizations/"` prefix).
        include_incidents: When `True` (default), includes active service incidents in
            addition to planned maintenance notices so compound operational risk is visible.

    Returns:
        A JSON dictionary matching `FetchOrgServiceHealthOutput` containing normalized
        `RawMaintenanceEvent` records with `source_api="personalized_service_health"`.
    """
    tool_name = "fetch_organization_service_health_events"
    validated, error = validate_tool_input(
        FetchOrgServiceHealthInput,
        {
            "organization_id": organization_id,
            "include_incidents": include_incidents,
        },
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    try:
        gateway = GcpOrganizationGateway()
        events = await gateway.fetch_organization_service_health_events(
            validated.organization_id,
            include_incidents=validated.include_incidents,
        )
        output = FetchOrgServiceHealthOutput(
            organization_id=validated.organization_id,
            total_events=len(events),
            events=events,
        )
        return output.model_dump(mode="json")
    except Exception as exc:
        return build_guided_error(
            exc,
            tool_name=tool_name,
            context={"organization_id": validated.organization_id},
        )


async def classify_maintenance_impact_batch(
    events: list[dict[str, Any]],
    reference_utc_iso: str = "",
) -> dict[str, Any]:
    """Classify a batch of upcoming GCP maintenance events into impact tiers and risk scores.

    Applies deterministic, transparent SRE blast-radius scoring based on environment
    tier, disruption pattern (`HARD_DOWNTIME`, `FAILOVER_CONNECTION_RESET`,
    `ROLLING_NODE_RESTART`, `LIVE_MIGRATION_NO_DOWNTIME`), statefulness, high
    availability, maintenance category, urgency (days until start), and availability of
    operator controls (`RESCHEDULE`, `APPLY`, `MANAGE_POLICY`).

    Args:
        events: List of `RawMaintenanceEvent` dictionaries produced by
            `fetch_project_upcoming_maintenances` and/or
            `fetch_organization_service_health_events`.
        reference_utc_iso: Optional RFC 3339 UTC timestamp (e.g.,
            `"2026-12-01T00:00:00Z"`) used as the clock reference for deterministic
            testing. Leave empty to use current UTC time.

    Returns:
        A JSON dictionary matching `ClassifyMaintenanceBatchOutput` containing
        `counts_by_impact_tier` and `classified_events` sorted from highest blast-radius
        score (`CRITICAL`) to lowest (`INFORMATIONAL`).
    """
    tool_name = "classify_maintenance_impact_batch"
    validated, error = validate_tool_input(
        ClassifyMaintenanceBatchInput,
        {
            "events": events,
            "reference_utc_iso": reference_utc_iso,
        },
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    try:
        classified = classify_maintenance_events(
            validated.events,
            reference_utc_iso=validated.reference_utc_iso,
        )
        tier_counts = dict(Counter(item.impact_tier.value for item in classified))
        output = ClassifyMaintenanceBatchOutput(
            total_classified=len(classified),
            counts_by_impact_tier=tier_counts,
            classified_events=classified,
        )
        return output.model_dump(mode="json")
    except Exception as exc:
        return build_guided_error(
            exc,
            tool_name=tool_name,
            context={"event_count": len(validated.events)},
        )


async def generate_pre_maintenance_runbook(
    classified_event: dict[str, Any],
) -> dict[str, Any]:
    """Build a service-specific, time-phased pre-maintenance preparation runbook.

    Generates concrete engineering guidance to execute AHEAD of a scheduled GCP
    maintenance window, including milestone checklists (`T-14d` through post-window
    verification), copy-pasteable `gcloud`/`kubectl` verification and backup commands,
    rollback contingencies, and a stakeholder communication template.

    Args:
        classified_event: A single `ClassifiedMaintenanceEvent` dictionary returned by
            `classify_maintenance_impact_batch`.

    Returns:
        A JSON dictionary matching `GenerateRunbookOutput` containing a structured
        `PreMaintenanceRunbook` ready for engineering handoff.
    """
    tool_name = "generate_pre_maintenance_runbook"
    validated, error = validate_tool_input(
        GenerateRunbookInput,
        {"classified_event": classified_event},
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    try:
        runbook = build_pre_maintenance_runbook(validated.classified_event)
        output = GenerateRunbookOutput(runbook=runbook)
        return output.model_dump(mode="json")
    except Exception as exc:
        return build_guided_error(exc, tool_name=tool_name)

"""Dual deprecation audit tools separating GCP platform and software-provider EOL cycles."""

from __future__ import annotations

from collections import Counter
from typing import Any

from gcp_maintenance_agent.schemas.deprecation import (
    AuditGcpDeprecationsInput,
    AuditGcpDeprecationsOutput,
    AuditSoftwareDeprecationsInput,
    AuditSoftwareDeprecationsOutput,
)
from gcp_maintenance_agent.services.deprecation_catalog import DeprecationCatalogService
from gcp_maintenance_agent.services.gcp_clients import GcpOrganizationGateway
from gcp_maintenance_agent.tools.validation import build_guided_error, validate_tool_input


async def audit_gcp_platform_deprecations(
    project_ids: list[str],
    regions: list[str] | None = None,
    project_environments: dict[str, str] | None = None,
    reference_date_iso: str = "",
) -> dict[str, Any]:
    """Audit, categorize, and flag Google Cloud platform & API deprecations across projects.

    Iterates across all specified GCP projects and queries the Google Cloud Recommender
    API (`google.cloud.deprecation.GeneralRecommender`) across `global` and active
    workload regions. Categorizes every finding under `source_type="GCP_PLATFORM"` into
    `API_SUNSET`, `SERVICE_RETIREMENT`, `BREAKING_CHANGE`, `MACHINE_OR_HARDWARE_EOL`, or
    `OS_IMAGE_EOL`, and flags items nearing or past sunset.

    IAM Prerequisites:
        Requires `roles/recommender.viewer` across target projects or organization.

    Args:
        project_ids: List of active GCP project IDs (1 to 500) to scan for GCP-native
            deprecations and breaking changes.
        regions: Optional list of GCP locations to query (defaults to `["global",
            "us-central1", "us-east1", "europe-west1"]`).
        project_environments: Optional map of `project_id -> environment_tier` used to
            prioritize production deprecations as `CRITICAL` or `HIGH`.
        reference_date_iso: Optional ISO date (`YYYY-MM-DD`) for deterministic evaluation
            runs. Leave empty to use current UTC date.

    Returns:
        A JSON dictionary matching `AuditGcpDeprecationsOutput` with categorized
        `DeprecationFinding` objects (`source_type="GCP_PLATFORM"`), counts by category
        and lifecycle status, and any per-project permission warnings.
    """
    tool_name = "audit_gcp_platform_deprecations"
    payload: dict[str, Any] = {
        "project_ids": project_ids,
        "project_environments": project_environments or {},
        "reference_date_iso": reference_date_iso,
    }
    if regions:
        payload["regions"] = regions

    validated, error = validate_tool_input(
        AuditGcpDeprecationsInput,
        payload,
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    try:
        gateway = GcpOrganizationGateway()
        findings, project_errors = await gateway.fetch_gcp_platform_deprecations(
            validated.project_ids,
            regions=validated.regions,
            project_environments=validated.project_environments,
            reference_date_iso=validated.reference_date_iso,
        )
        output = AuditGcpDeprecationsOutput(
            projects_scanned=len(validated.project_ids),
            total_findings=len(findings),
            flagged_findings_count=sum(1 for f in findings if f.flagged_for_action),
            counts_by_category=dict(Counter(f.category.value for f in findings)),
            counts_by_status=dict(Counter(f.lifecycle_status.value for f in findings)),
            findings=findings,
            project_errors=project_errors,
        )
        return output.model_dump(mode="json")
    except Exception as exc:
        return build_guided_error(
            exc,
            tool_name=tool_name,
            context={"project_count": len(validated.project_ids)},
        )


async def audit_software_provider_deprecations(
    organization_id: str,
    project_ids: list[str] | None = None,
    project_environments: dict[str, str] | None = None,
    eol_warning_horizon_days: int = 365,
    reference_date_iso: str = "",
) -> dict[str, Any]:
    """Audit, categorize, and flag upstream software-provider deprecations across GCP workloads.

    Inventories deployed database engines (PostgreSQL, MySQL, SQL Server, Redis),
    Kubernetes cluster minor versions, language runtimes (Python, Node.js, .NET, Go),
    OS distributions (Debian, Ubuntu, RHEL), and orchestration frameworks (Apache Airflow)
    across the GCP organization via Cloud Asset Inventory (`cloudasset.googleapis.com`).
    Cross-references every detected version against upstream software-provider EOL
    schedules (via public `endoflife.date` API + curated public lifecycle catalog).

    Explicitly separates self-managed vendor software (`SOFTWARE_PROVIDER`) from
    GCP-managed services running an upstream software engine (`SHARED_MANAGED_RUNTIME`),
    preserving exact vendor attribution (`provider_name`) and flagging `PAST_EOL`,
    `CRITICAL_WINDOW` (<= 90d), and `UPCOMING_EOL` (<= 180d) workloads.

    IAM Prerequisites:
        Requires `roles/cloudasset.viewer` at the organization level.

    Args:
        organization_id: Numeric Google Cloud Organization ID (6 to 20 digits).
        project_ids: Optional list of project IDs to scope inventory filtering.
        project_environments: Optional mapping of `project_id -> environment_tier` for
            severity scoring.
        eol_warning_horizon_days: Flag software cycles reaching upstream EOL within this
            many days (30 to 1095, default 365).
        reference_date_iso: Optional ISO date (`YYYY-MM-DD`) for deterministic testing.

    Returns:
        A JSON dictionary matching `AuditSoftwareDeprecationsOutput` grouped by vendor
        (`counts_by_provider`), technical category (`counts_by_category`), and
        attribution (`counts_by_source_type`), plus `unmapped_software`.
    """
    tool_name = "audit_software_provider_deprecations"
    validated, error = validate_tool_input(
        AuditSoftwareDeprecationsInput,
        {
            "organization_id": organization_id,
            "project_ids": project_ids or [],
            "project_environments": project_environments or {},
            "eol_warning_horizon_days": eol_warning_horizon_days,
            "reference_date_iso": reference_date_iso,
        },
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    try:
        gateway = GcpOrganizationGateway()
        inventory = await gateway.inventory_software_stacks(
            validated.organization_id,
            project_ids=validated.project_ids or None,
            project_environments=validated.project_environments,
        )
        catalog = DeprecationCatalogService()
        findings, unmapped = await catalog.evaluate_software_inventory(
            inventory,
            warning_horizon_days=validated.eol_warning_horizon_days,
            reference_date_iso=validated.reference_date_iso,
        )
        output = AuditSoftwareDeprecationsOutput(
            organization_id=validated.organization_id,
            inventory_items_evaluated=len(inventory),
            total_findings=len(findings),
            flagged_findings_count=sum(1 for f in findings if f.flagged_for_action),
            counts_by_provider=dict(Counter(f.provider_name for f in findings)),
            counts_by_category=dict(Counter(f.category.value for f in findings)),
            counts_by_source_type=dict(Counter(f.source_type.value for f in findings)),
            findings=findings,
            unmapped_software=unmapped,
        )
        return output.model_dump(mode="json")
    except Exception as exc:
        return build_guided_error(
            exc,
            tool_name=tool_name,
            context={"organization_id": validated.organization_id},
        )

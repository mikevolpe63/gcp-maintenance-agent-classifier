"""Strict Pydantic JSON schemas for GCP project discovery, maintenance events, and runbooks."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import Field

from gcp_maintenance_agent.schemas.common import StrictSchema

ORG_ID_PATTERN = r"^\d{6,20}$"
PROJECT_ID_PATTERN = r"^[a-z][a-z0-9\-]{4,28}[a-z0-9]$"


class EnvironmentTier(str, Enum):
    """Workload environment criticality inferred from project ID, labels, and folders."""

    PRODUCTION = "production"
    STAGING = "staging"
    DEVELOPMENT = "development"
    SHARED_INFRASTRUCTURE = "shared_infrastructure"
    UNKNOWN = "unknown"


class ImpactTier(str, Enum):
    """Classified operational impact severity for an upcoming maintenance event."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFORMATIONAL = "INFORMATIONAL"


class MaintenanceControlType(str, Enum):
    """User-controllable actions exposed by the Google Cloud Unified Maintenance API."""

    APPLY = "APPLY"
    RESCHEDULE = "RESCHEDULE"
    MANAGE_POLICY = "MANAGE_POLICY"
    CONTROL_UNSPECIFIED = "CONTROL_UNSPECIFIED"


class GcpProjectRecord(StrictSchema):
    """Metadata for an active GCP project discovered under an organization."""

    project_id: str = Field(
        ...,
        pattern=PROJECT_ID_PATTERN,
        description="Globally unique GCP project ID (e.g., 'payments-prod-01').",
    )
    project_number: str = Field(
        default="",
        description="Numeric GCP project number.",
    )
    display_name: str = Field(
        default="",
        description="Human-friendly project display name.",
    )
    parent: str = Field(
        default="",
        description="Immediate parent resource ('organizations/...' or 'folders/...').",
    )
    folder_path: list[str] = Field(
        default_factory=list,
        description="Ancestry folder names from organization root to this project.",
    )
    labels: dict[str, str] = Field(
        default_factory=dict,
        description="GCP resource labels attached to the project.",
    )
    environment_tier: EnvironmentTier = Field(
        default=EnvironmentTier.UNKNOWN,
        description="Inferred environment criticality tier.",
    )
    state: str = Field(
        default="ACTIVE",
        description="Resource Manager lifecycle state.",
    )


class DiscoverProjectsInput(StrictSchema):
    """Strict input schema for discovering all active projects in a GCP organization."""

    organization_id: str = Field(
        ...,
        pattern=ORG_ID_PATTERN,
        description="Numeric GCP Organization ID (e.g., '123456789012').",
    )
    include_environments: list[EnvironmentTier] = Field(
        default_factory=list,
        description="Optional filter restricting returned projects to specific environment tiers.",
    )
    label_filter: dict[str, str] = Field(
        default_factory=dict,
        description="Optional exact key-value project label filters.",
    )
    max_projects: int = Field(
        default=500,
        ge=1,
        le=5000,
        description="Upper bound on projects returned in a single scan.",
    )


class DiscoverProjectsOutput(StrictSchema):
    """Structured output of organization-wide project discovery."""

    status: Literal["success"] = "success"
    organization_id: str = Field(..., description="Audited GCP Organization ID.")
    total_projects_discovered: int = Field(..., ge=0)
    projects_by_environment: dict[str, int] = Field(default_factory=dict)
    projects: list[GcpProjectRecord] = Field(default_factory=list)
    skipped_folders: list[str] = Field(
        default_factory=list,
        description="Folder resource names skipped due to permission boundaries.",
    )


class RawMaintenanceEvent(StrictSchema):
    """Normalized upcoming maintenance record from Unified Maintenance API or Service Health."""

    event_id: str = Field(..., min_length=1, description="Unique event or resourceMaintenance ID.")
    source_api: Literal["unified_maintenance_api", "personalized_service_health"] = Field(
        ...,
        description="Authoritative Google Cloud API that reported the event.",
    )
    project_id: str = Field(..., description="Affected GCP project ID (or 'organization-wide').")
    location: str = Field(default="global", description="Region, zone, or 'global'.")
    service_name: str = Field(
        ...,
        description="GCP service name (e.g., 'Cloud SQL', 'GKE', 'Compute Engine', 'Memorystore').",
    )
    resource_name: str = Field(
        ...,
        description="Full or relative GCP resource identifier undergoing maintenance.",
    )
    resource_type: str = Field(
        default="",
        description="GCP resource type (e.g., 'sqladmin.googleapis.com/Instance').",
    )
    title: str = Field(..., description="Short summary of the maintenance operation.")
    description: str = Field(default="", description="Detailed maintenance event description.")
    maintenance_category: Literal[
        "INFRASTRUCTURE",
        "SERVICE_UPDATE",
        "PLANNED_MAINTENANCE",
        "MAINTENANCE_CATEGORY_UNSPECIFIED",
    ] = Field(
        default="MAINTENANCE_CATEGORY_UNSPECIFIED",
        description="Unified Maintenance API MaintenanceCategory or PSH category.",
    )
    state: str = Field(
        default="SCHEDULED",
        description="Lifecycle state (e.g., SCHEDULED, RUNNING, SUCCEEDED, CANCELLED).",
    )
    scheduled_start_time: str = Field(
        ...,
        description="RFC 3339 UTC timestamp when maintenance is scheduled to begin.",
    )
    scheduled_end_time: str = Field(
        default="",
        description="RFC 3339 UTC timestamp when maintenance is scheduled to conclude.",
    )
    user_controllable: bool = Field(
        default=False,
        description="True when the operator can reschedule or apply the maintenance on demand.",
    )
    available_controls: list[MaintenanceControlType] = Field(
        default_factory=list,
        description="Supported MaintenanceControl enum values.",
    )
    is_stateful: bool = Field(
        default=False,
        description="Whether the affected resource stores stateful data or active sessions.",
    )
    has_high_availability: bool = Field(
        default=False,
        description="Whether regional HA, multi-zone failover, or live migration mitigates outage.",
    )
    expected_disruption_type: Literal[
        "HARD_DOWNTIME",
        "FAILOVER_CONNECTION_RESET",
        "ROLLING_NODE_RESTART",
        "CONTROL_PLANE_ONLY",
        "LIVE_MIGRATION_NO_DOWNTIME",
        "UNKNOWN",
    ] = Field(
        default="UNKNOWN",
        description="Expected operational disruption pattern during the window.",
    )
    environment_tier: EnvironmentTier = Field(
        default=EnvironmentTier.UNKNOWN,
        description="Environment criticality inherited from the owning project.",
    )
    labels: dict[str, str] = Field(default_factory=dict)


class FetchProjectMaintenanceInput(StrictSchema):
    """Strict input schema for fetching upcoming maintenance across one or more GCP projects."""

    project_ids: list[str] = Field(
        ...,
        min_length=1,
        max_length=500,
        description="List of active GCP project IDs to query via Unified Maintenance & PSH APIs.",
    )
    lookahead_days: int = Field(
        default=90,
        ge=1,
        le=365,
        description="Only include maintenance events starting within this many days.",
    )
    project_environments: dict[str, EnvironmentTier] = Field(
        default_factory=dict,
        description="Optional map of project_id -> EnvironmentTier from discovery stage.",
    )
    reference_utc_iso: str = Field(
        default="",
        description="Optional RFC 3339 reference timestamp for deterministic lookahead evaluation.",
    )


class FetchProjectMaintenanceOutput(StrictSchema):
    """Structured output aggregating maintenance events across queried GCP projects."""

    status: Literal["success"] = "success"
    projects_scanned: int = Field(..., ge=0)
    projects_with_events: int = Field(..., ge=0)
    total_events: int = Field(..., ge=0)
    events: list[RawMaintenanceEvent] = Field(default_factory=list)
    project_errors: dict[str, str] = Field(
        default_factory=dict,
        description="Per-project non-fatal access/API-disabled warnings encountered during fan-out.",
    )


class FetchOrgServiceHealthInput(StrictSchema):
    """Strict input schema for querying organization-level Personalized Service Health events."""

    organization_id: str = Field(
        ...,
        pattern=ORG_ID_PATTERN,
        description="Numeric GCP Organization ID.",
    )
    include_incidents: bool = Field(
        default=True,
        description="Include active service incidents alongside planned maintenance events.",
    )


class FetchOrgServiceHealthOutput(StrictSchema):
    """Structured output for organization-wide Personalized Service Health events."""

    status: Literal["success"] = "success"
    organization_id: str
    total_events: int = Field(..., ge=0)
    events: list[RawMaintenanceEvent] = Field(default_factory=list)


class ClassifiedMaintenanceEvent(StrictSchema):
    """Maintenance event enriched with impact tier, blast-radius score, and rationale."""

    event: RawMaintenanceEvent
    impact_tier: ImpactTier = Field(..., description="Classified severity tier (CRITICAL..INFORMATIONAL).")
    blast_radius_score: int = Field(
        ...,
        ge=0,
        le=100,
        description="Normalized 0-100 operational risk score.",
    )
    days_until_start: float = Field(
        ...,
        description="Days remaining until scheduled_start_time (negative if already started).",
    )
    impact_rationale: list[str] = Field(
        ...,
        min_length=1,
        description="Transparent deterministic factors explaining the assigned impact tier.",
    )
    immediate_pre_maintenance_actions: list[str] = Field(
        ...,
        min_length=1,
        description="Top concrete actions engineering teams should take ahead of the window.",
    )
    recommended_control_action: str = Field(
        ...,
        description="Recommended use of RESCHEDULE, APPLY (test-first), or MANAGE_POLICY controls.",
    )


class ClassifyMaintenanceBatchInput(StrictSchema):
    """Strict input schema for classifying a batch of upcoming maintenance events."""

    events: list[RawMaintenanceEvent] = Field(
        ...,
        description="List of normalized RawMaintenanceEvent records to classify by impact.",
    )
    reference_utc_iso: str = Field(
        default="",
        description="Optional RFC 3339 reference timestamp for deterministic evaluation tests.",
    )


class ClassifyMaintenanceBatchOutput(StrictSchema):
    """Structured batch impact classification output sorted by highest risk first."""

    status: Literal["success"] = "success"
    total_classified: int = Field(..., ge=0)
    counts_by_impact_tier: dict[str, int] = Field(default_factory=dict)
    classified_events: list[ClassifiedMaintenanceEvent] = Field(default_factory=list)


class PreMaintenanceRunbook(StrictSchema):
    """Actionable step-by-step preparation playbook ahead of a scheduled GCP maintenance event."""

    event_id: str
    project_id: str
    service_name: str
    resource_name: str
    impact_tier: ImpactTier
    summary: str
    timeline_checklist: dict[str, list[str]] = Field(
        ...,
        description="Time-phased actions keyed by milestone (e.g., T-14d, T-7d, T-24h, T-1h, Post).",
    )
    verification_commands: list[str] = Field(
        default_factory=list,
        description="Read-only gcloud/kubectl verification commands operators can copy and run.",
    )
    mitigation_commands: list[str] = Field(
        default_factory=list,
        description="Pre-maintenance preparation commands (backups, snapshots, PDB checks).",
    )
    rollback_and_contingency_plan: list[str] = Field(
        default_factory=list,
        description="Contingency procedures if the workload degrades after maintenance.",
    )
    communication_template: str = Field(
        ...,
        description="Ready-to-send stakeholder maintenance notice.",
    )


class GenerateRunbookInput(StrictSchema):
    """Strict input schema for generating a tailored pre-maintenance runbook."""

    classified_event: ClassifiedMaintenanceEvent = Field(
        ...,
        description="Classified maintenance event for which to build a pre-maintenance playbook.",
    )


class GenerateRunbookOutput(StrictSchema):
    """Structured output wrapping a pre-maintenance runbook."""

    status: Literal["success"] = "success"
    runbook: PreMaintenanceRunbook


class RescheduleMaintenanceInput(StrictSchema):
    """Strict input schema for HITL-gated maintenance rescheduling."""

    project_id: str = Field(..., pattern=PROJECT_ID_PATTERN)
    location: str = Field(..., min_length=2)
    maintenance_id: str = Field(..., min_length=1)
    resource_name: str = Field(..., min_length=1)
    proposed_start_time_utc: str = Field(
        ...,
        description="RFC 3339 UTC timestamp for the proposed new maintenance start time.",
    )
    justification: str = Field(
        ...,
        min_length=10,
        description="Business/operational justification recorded in the audit log.",
    )


class RescheduleMaintenanceOutput(StrictSchema):
    """Structured outcome for a HITL-gated reschedule request."""

    status: Literal["pending_confirmation", "executed", "dry_run_approved", "rejected"]
    project_id: str
    maintenance_id: str
    proposed_start_time_utc: str
    message: str


class TriggerOnDemandMaintenanceInput(StrictSchema):
    """Strict input schema for HITL-gated on-demand maintenance application."""

    project_id: str = Field(..., pattern=PROJECT_ID_PATTERN)
    location: str = Field(..., min_length=2)
    maintenance_id: str = Field(..., min_length=1)
    resource_name: str = Field(..., min_length=1)
    environment_tier: EnvironmentTier = Field(...)
    justification: str = Field(..., min_length=10)


class TriggerOnDemandMaintenanceOutput(StrictSchema):
    """Structured outcome for a HITL-gated on-demand maintenance trigger."""

    status: Literal["pending_confirmation", "executed", "dry_run_approved", "rejected"]
    project_id: str
    maintenance_id: str
    message: str


class CreateRemediationTicketInput(StrictSchema):
    """Strict input schema for HITL-gated creation of a change-management ticket."""

    project_id: str = Field(..., pattern=PROJECT_ID_PATTERN)
    title: str = Field(..., min_length=5, max_length=200)
    priority: Literal["P0", "P1", "P2", "P3"]
    affected_resource: str = Field(..., min_length=1)
    due_date_utc: str = Field(..., description="Target remediation deadline (ISO 8601 date/time).")
    recommended_steps: list[str] = Field(..., min_length=1)


class CreateRemediationTicketOutput(StrictSchema):
    """Structured outcome for a HITL-gated change-management ticket request."""

    status: Literal["pending_confirmation", "created", "dry_run_approved", "rejected"]
    ticket_id: str = ""
    project_id: str
    message: str

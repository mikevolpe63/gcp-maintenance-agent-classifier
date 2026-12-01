"""Strict Pydantic JSON schemas for GCP platform and software-provider deprecation audits."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import Field

from gcp_maintenance_agent.schemas.common import StrictSchema
from gcp_maintenance_agent.schemas.maintenance import (
    EnvironmentTier,
    ImpactTier,
    ORG_ID_PATTERN,
)


class DeprecationSourceType(str, Enum):
    """Distinguishes GCP platform deprecations from upstream software-provider EOL cycles."""

    GCP_PLATFORM = "GCP_PLATFORM"
    SOFTWARE_PROVIDER = "SOFTWARE_PROVIDER"
    SHARED_MANAGED_RUNTIME = "SHARED_MANAGED_RUNTIME"


class DeprecationCategory(str, Enum):
    """Normalized functional category for categorizing and routing deprecations."""

    API_SUNSET = "API_SUNSET"
    SERVICE_RETIREMENT = "SERVICE_RETIREMENT"
    BREAKING_CHANGE = "BREAKING_CHANGE"
    DATABASE_ENGINE_EOL = "DATABASE_ENGINE_EOL"
    KUBERNETES_VERSION_EOL = "KUBERNETES_VERSION_EOL"
    RUNTIME_LANGUAGE_EOL = "RUNTIME_LANGUAGE_EOL"
    OS_IMAGE_EOL = "OS_IMAGE_EOL"
    ORCHESTRATION_FRAMEWORK_EOL = "ORCHESTRATION_FRAMEWORK_EOL"
    MACHINE_OR_HARDWARE_EOL = "MACHINE_OR_HARDWARE_EOL"


class DeprecationLifecycleStatus(str, Enum):
    """Urgency stage of a deprecation relative to its end-of-life / sunset date."""

    PAST_EOL = "PAST_EOL"
    CRITICAL_WINDOW = "CRITICAL_WINDOW"  # <= 90 days
    UPCOMING_EOL = "UPCOMING_EOL"  # 91 - 180 days
    DEPRECATED_LONG_HORIZON = "DEPRECATED_LONG_HORIZON"  # 181 - 365 days
    EXTENDED_SUPPORT_ONLY = "EXTENDED_SUPPORT_ONLY"
    SUPPORTED = "SUPPORTED"


class SoftwareInventoryItem(StrictSchema):
    """Detected software product & version running on a GCP resource."""

    project_id: str
    location: str = "global"
    gcp_service: str = Field(
        ...,
        description="Host GCP service (e.g., 'Cloud SQL', 'GKE', 'Cloud Run', 'Compute Engine').",
    )
    resource_name: str
    product_slug: str = Field(
        ...,
        description="Normalized endoflife.date product slug (e.g., 'postgresql', 'kubernetes', 'python').",
    )
    version_cycle: str = Field(
        ...,
        description="Major/minor version cycle (e.g., '13', '1.29', '3.9', '8.0').",
    )
    environment_tier: EnvironmentTier = EnvironmentTier.UNKNOWN


class DeprecationFinding(StrictSchema):
    """Unified deprecation record categorized by both provider origin and technical domain."""

    finding_id: str = Field(..., min_length=1)
    project_id: str
    location: str = "global"
    gcp_service: str
    resource_name: str
    source_type: DeprecationSourceType = Field(
        ...,
        description=(
            "Explicit attribution: GCP_PLATFORM (Google Cloud API/service), "
            "SOFTWARE_PROVIDER (upstream OS/runtime/DB vendor), or "
            "SHARED_MANAGED_RUNTIME (managed GCP service running an EOL vendor engine)."
        ),
    )
    provider_name: str = Field(
        ...,
        description=(
            "Authoritative vendor or foundation issuing the deprecation "
            "(e.g., 'Google Cloud', 'PostgreSQL Global Development Group', 'Python Software Foundation')."
        ),
    )
    category: DeprecationCategory = Field(..., description="Technical deprecation category.")
    product_or_api: str = Field(..., description="Deprecated API, service, engine, runtime, or OS.")
    current_version: str = Field(default="", description="Detected version or API release.")
    recommended_target_version: str = Field(
        default="",
        description="Supported upgrade target version or replacement GCP API/service.",
    )
    eol_or_sunset_date: str = Field(
        ...,
        description="ISO 8601 date (YYYY-MM-DD) when support ends or breaking change activates.",
    )
    days_until_eol: int = Field(
        ...,
        description="Days until sunset/EOL (negative indicates already past EOL).",
    )
    lifecycle_status: DeprecationLifecycleStatus
    severity: ImpactTier
    flagged_for_action: bool = Field(
        ...,
        description="True when lifecycle_status requires proactive migration tracking.",
    )
    summary: str
    migration_recommendations: list[str] = Field(..., min_length=1)
    documentation_url: str = Field(
        default="",
        description="Public vendor or Google Cloud migration documentation URL.",
    )
    environment_tier: EnvironmentTier = EnvironmentTier.UNKNOWN


class AuditGcpDeprecationsInput(StrictSchema):
    """Strict input schema for auditing GCP-native platform & API deprecations across projects."""

    project_ids: list[str] = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Active GCP project IDs to scan via Recommender API & Asset Inventory.",
    )
    regions: list[str] = Field(
        default_factory=lambda: ["global", "us-central1", "us-east1", "europe-west1"],
        description="Locations queried for google.cloud.deprecation.GeneralRecommender.",
    )
    project_environments: dict[str, EnvironmentTier] = Field(default_factory=dict)
    reference_date_iso: str = Field(
        default="",
        description="Optional ISO date (YYYY-MM-DD) for deterministic evaluation tests.",
    )


class AuditGcpDeprecationsOutput(StrictSchema):
    """Structured output of GCP platform deprecation audit across the organization."""

    status: Literal["success"] = "success"
    projects_scanned: int = Field(..., ge=0)
    total_findings: int = Field(..., ge=0)
    flagged_findings_count: int = Field(..., ge=0)
    counts_by_category: dict[str, int] = Field(default_factory=dict)
    counts_by_status: dict[str, int] = Field(default_factory=dict)
    findings: list[DeprecationFinding] = Field(default_factory=list)
    project_errors: dict[str, str] = Field(default_factory=dict)


class AuditSoftwareDeprecationsInput(StrictSchema):
    """Strict input schema for auditing upstream software-provider deprecations across an org."""

    organization_id: str = Field(
        ...,
        pattern=ORG_ID_PATTERN,
        description="Numeric GCP Organization ID to inventory via Cloud Asset Inventory.",
    )
    project_ids: list[str] = Field(
        default_factory=list,
        description="Optional list of project IDs to scope inventory filtering.",
    )
    project_environments: dict[str, EnvironmentTier] = Field(default_factory=dict)
    eol_warning_horizon_days: int = Field(
        default=365,
        ge=30,
        le=1095,
        description="Flag software versions reaching EOL within this many days.",
    )
    reference_date_iso: str = Field(
        default="",
        description="Optional ISO date (YYYY-MM-DD) for deterministic evaluation tests.",
    )


class AuditSoftwareDeprecationsOutput(StrictSchema):
    """Structured output of software-provider deprecation audit across GCP workloads."""

    status: Literal["success"] = "success"
    organization_id: str
    inventory_items_evaluated: int = Field(..., ge=0)
    total_findings: int = Field(..., ge=0)
    flagged_findings_count: int = Field(..., ge=0)
    counts_by_provider: dict[str, int] = Field(default_factory=dict)
    counts_by_category: dict[str, int] = Field(default_factory=dict)
    counts_by_source_type: dict[str, int] = Field(default_factory=dict)
    findings: list[DeprecationFinding] = Field(default_factory=list)
    unmapped_software: list[str] = Field(
        default_factory=list,
        description="Detected software products without a known lifecycle mapping.",
    )

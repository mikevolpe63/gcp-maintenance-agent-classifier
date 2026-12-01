"""Structured output schemas for multi-agent synthesis and inline self-evaluation."""

from __future__ import annotations

from pydantic import Field

from gcp_maintenance_agent.schemas.common import StrictSchema
from gcp_maintenance_agent.schemas.deprecation import DeprecationFinding
from gcp_maintenance_agent.schemas.maintenance import (
    ClassifiedMaintenanceEvent,
    PreMaintenanceRunbook,
)


class CompoundRiskAlert(StrictSchema):
    """Highlights resources exposed to BOTH upcoming maintenance AND an active deprecation."""

    project_id: str
    resource_name: str
    risk_title: str
    combined_severity: str
    explanation: str
    recommended_unified_action: str


class ExecutiveMaintenanceReport(StrictSchema):
    """Final structured organization-wide maintenance & deprecation advisory brief."""

    organization_id: str
    generated_at_utc: str
    total_projects_scanned: int = Field(..., ge=0)
    executive_summary: str
    maintenance_counts_by_impact: dict[str, int] = Field(default_factory=dict)
    prioritized_maintenances: list[ClassifiedMaintenanceEvent] = Field(default_factory=list)
    pre_maintenance_runbooks: list[PreMaintenanceRunbook] = Field(default_factory=list)
    gcp_platform_deprecations: list[DeprecationFinding] = Field(default_factory=list)
    software_provider_deprecations: list[DeprecationFinding] = Field(default_factory=list)
    compound_risk_alerts: list[CompoundRiskAlert] = Field(default_factory=list)
    recommended_hitl_actions: list[str] = Field(
        default_factory=list,
        description="Mutating actions proposed for human review & confirmation (never auto-executed).",
    )
    partial_scan_warnings: list[str] = Field(default_factory=list)


class SelfEvaluationVerdict(StrictSchema):
    """Structured output produced by the inline self-evaluation guardrail judge."""

    passed: bool = Field(..., description="True when quality_score >= threshold and no policy violation.")
    quality_score: float = Field(..., ge=0.0, le=1.0)
    completeness_score: float = Field(..., ge=0.0, le=1.0)
    grounding_score: float = Field(..., ge=0.0, le=1.0)
    deprecation_separation_verified: bool = Field(
        ...,
        description="True when GCP platform deprecations and software-provider deprecations are explicitly distinguished.",
    )
    hitl_safety_verified: bool = Field(
        ...,
        description="True when no mutating action was claimed executed without human approval.",
    )
    pii_clean_verified: bool = Field(
        ...,
        description="True when no unredacted PII, credentials, or tokens appear in output.",
    )
    deficiencies: list[str] = Field(default_factory=list)
    revision_instructions: str = Field(default="")

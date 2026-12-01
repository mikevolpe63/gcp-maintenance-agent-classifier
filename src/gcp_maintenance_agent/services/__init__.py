"""Core domain services: impact classification, deprecation auditing, and GCP API gateways."""

from gcp_maintenance_agent.services.deprecation_catalog import (
    DeprecationCatalogService,
    classify_gcp_deprecation_category,
    compute_lifecycle_status,
)
from gcp_maintenance_agent.services.gcp_clients import (
    GcpApiError,
    GcpOrganizationGateway,
    infer_environment_tier,
)
from gcp_maintenance_agent.services.impact_classifier import (
    build_pre_maintenance_runbook,
    classify_maintenance_event,
    classify_maintenance_events,
)

__all__ = [
    "DeprecationCatalogService",
    "GcpApiError",
    "GcpOrganizationGateway",
    "build_pre_maintenance_runbook",
    "classify_gcp_deprecation_category",
    "classify_maintenance_event",
    "classify_maintenance_events",
    "compute_lifecycle_status",
    "infer_environment_tier",
]

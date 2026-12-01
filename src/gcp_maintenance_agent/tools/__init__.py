"""ADK tool functions with strict schemas, descriptive names, and HITL confirmation hooks."""

from gcp_maintenance_agent.tools.deprecation_tools import (
    audit_gcp_platform_deprecations,
    audit_software_provider_deprecations,
)
from gcp_maintenance_agent.tools.discovery_tools import (
    discover_gcp_organization_projects,
)
from gcp_maintenance_agent.tools.hitl_remediation_tools import (
    create_maintenance_remediation_ticket,
    create_maintenance_remediation_ticket_tool,
    reschedule_gcp_maintenance_window,
    reschedule_gcp_maintenance_window_tool,
    trigger_on_demand_gcp_maintenance,
    trigger_on_demand_gcp_maintenance_tool,
)
from gcp_maintenance_agent.tools.maintenance_tools import (
    classify_maintenance_impact_batch,
    fetch_organization_service_health_events,
    fetch_project_upcoming_maintenances,
    generate_pre_maintenance_runbook,
)

__all__ = [
    "audit_gcp_platform_deprecations",
    "audit_software_provider_deprecations",
    "classify_maintenance_impact_batch",
    "create_maintenance_remediation_ticket",
    "create_maintenance_remediation_ticket_tool",
    "discover_gcp_organization_projects",
    "fetch_organization_service_health_events",
    "fetch_project_upcoming_maintenances",
    "generate_pre_maintenance_runbook",
    "reschedule_gcp_maintenance_window",
    "reschedule_gcp_maintenance_window_tool",
    "trigger_on_demand_gcp_maintenance",
    "trigger_on_demand_gcp_maintenance_tool",
]

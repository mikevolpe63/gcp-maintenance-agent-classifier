"""Unit tests for maintenance impact classification and pre-maintenance runbooks."""

from __future__ import annotations

from gcp_maintenance_agent.schemas.maintenance import (
    EnvironmentTier,
    ImpactTier,
    MaintenanceControlType,
    RawMaintenanceEvent,
)
from gcp_maintenance_agent.services.impact_classifier import (
    build_pre_maintenance_runbook,
    classify_maintenance_events,
)


def _sample_event(**overrides: object) -> RawMaintenanceEvent:
    base: dict[str, object] = {
        "event_id": "maint-001",
        "source_api": "unified_maintenance_api",
        "project_id": "payments-prod-01",
        "location": "us-central1",
        "service_name": "Cloud SQL",
        "resource_name": "//sqladmin.googleapis.com/projects/payments-prod-01/instances/db-primary",
        "title": "Cloud SQL OS Maintenance",
        "maintenance_category": "INFRASTRUCTURE",
        "scheduled_start_time": "2026-12-03T03:00:00Z",
        "scheduled_end_time": "2026-12-03T04:00:00Z",
        "user_controllable": True,
        "available_controls": [MaintenanceControlType.RESCHEDULE, MaintenanceControlType.APPLY],
        "is_stateful": True,
        "has_high_availability": False,
        "expected_disruption_type": "HARD_DOWNTIME",
        "environment_tier": EnvironmentTier.PRODUCTION,
    }
    base.update(overrides)
    return RawMaintenanceEvent.model_validate(base)


def test_single_zone_prod_stateful_imminent_is_critical() -> None:
    """Imminent single-zone production Cloud SQL maintenance must classify as CRITICAL."""
    critical_ev = _sample_event()
    dev_live_migration = _sample_event(
        event_id="maint-002",
        project_id="sandbox-dev-01",
        service_name="Compute Engine",
        resource_name="//compute.googleapis.com/projects/sandbox-dev-01/zones/us-central1-a/instances/vm-1",
        scheduled_start_time="2026-12-25T03:00:00Z",
        is_stateful=False,
        has_high_availability=True,
        expected_disruption_type="LIVE_MIGRATION_NO_DOWNTIME",
        environment_tier=EnvironmentTier.DEVELOPMENT,
        user_controllable=False,
        available_controls=[],
    )

    classified = classify_maintenance_events(
        [dev_live_migration, critical_ev],
        reference_utc_iso="2026-12-01T00:00:00Z",
    )

    # Sorted highest blast radius first
    assert classified[0].event.event_id == "maint-001"
    assert classified[0].impact_tier == ImpactTier.CRITICAL
    assert classified[0].blast_radius_score >= 75
    assert any("backup" in action.lower() for action in classified[0].immediate_pre_maintenance_actions)

    assert classified[1].event.event_id == "maint-002"
    assert classified[1].impact_tier in (ImpactTier.LOW, ImpactTier.INFORMATIONAL)


def test_pre_maintenance_runbook_contains_service_cli_commands() -> None:
    """Pre-maintenance runbooks must include time-phased checklists and gcloud commands."""
    classified = classify_maintenance_events(
        [_sample_event()],
        reference_utc_iso="2026-12-01T00:00:00Z",
    )[0]
    runbook = build_pre_maintenance_runbook(classified)

    assert "T-14d_to_T-7d" in runbook.timeline_checklist
    assert "T-1h_Pre_Flight" in runbook.timeline_checklist
    assert any("gcloud sql backups create" in cmd for cmd in runbook.mitigation_commands)
    assert "CRITICAL" in runbook.communication_template

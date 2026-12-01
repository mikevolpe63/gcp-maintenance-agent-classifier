"""Deterministic maintenance impact classification engine and pre-maintenance runbook builder."""

from __future__ import annotations

from datetime import datetime, timezone

from gcp_maintenance_agent.schemas.maintenance import (
    ClassifiedMaintenanceEvent,
    EnvironmentTier,
    ImpactTier,
    MaintenanceControlType,
    PreMaintenanceRunbook,
    RawMaintenanceEvent,
)

_ENV_WEIGHTS: dict[EnvironmentTier, int] = {
    EnvironmentTier.PRODUCTION: 35,
    EnvironmentTier.SHARED_INFRASTRUCTURE: 30,
    EnvironmentTier.UNKNOWN: 20,
    EnvironmentTier.STAGING: 15,
    EnvironmentTier.DEVELOPMENT: 5,
}

_DISRUPTION_WEIGHTS: dict[str, int] = {
    "HARD_DOWNTIME": 35,
    "FAILOVER_CONNECTION_RESET": 25,
    "ROLLING_NODE_RESTART": 18,
    "UNKNOWN": 18,
    "CONTROL_PLANE_ONLY": 10,
    "LIVE_MIGRATION_NO_DOWNTIME": 4,
}


def _parse_utc_timestamp(raw: str) -> datetime:
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _score_to_tier(score: int) -> ImpactTier:
    if score >= 75:
        return ImpactTier.CRITICAL
    if score >= 55:
        return ImpactTier.HIGH
    if score >= 35:
        return ImpactTier.MEDIUM
    if score >= 15:
        return ImpactTier.LOW
    return ImpactTier.INFORMATIONAL


def _recommended_control_guidance(event: RawMaintenanceEvent, tier: ImpactTier) -> str:
    controls = set(event.available_controls)
    if not event.user_controllable or not controls:
        return (
            "Maintenance is not user-controllable; rely on architectural resilience "
            "(multi-zone HA, retries, backups, and traffic drain) ahead of the window."
        )
    if tier in (ImpactTier.CRITICAL, ImpactTier.HIGH):
        if MaintenanceControlType.RESCHEDULE in controls:
            return (
                "RESCHEDULE control available: propose moving maintenance to a low-traffic "
                "change window (requires human confirmation) after validating in staging."
            )
        if MaintenanceControlType.APPLY in controls:
            return (
                "APPLY control available: apply on-demand during a staffed engineering window "
                "after completing backups and staging validation (requires human confirmation)."
            )
    if MaintenanceControlType.APPLY in controls and event.environment_tier in (
        EnvironmentTier.STAGING,
        EnvironmentTier.DEVELOPMENT,
    ):
        return (
            "APPLY control available on non-production resource: trigger early on-demand "
            "application to validate compatibility ahead of production windows."
        )
    if MaintenanceControlType.MANAGE_POLICY in controls:
        return (
            "MANAGE_POLICY control available: align recurring maintenance window policies "
            "and maintenance exclusions with business-critical freeze periods."
        )
    return "Review available maintenance controls in the Google Cloud Unified Maintenance console."


def _immediate_actions_for_event(event: RawMaintenanceEvent, tier: ImpactTier) -> list[str]:
    service = event.service_name.lower()
    actions: list[str] = []

    if "sql" in service or "alloydb" in service or "database" in service or event.is_stateful:
        actions.append(
            "Take a verified on-demand backup/snapshot and confirm Point-in-Time Recovery (PITR) "
            "retention before the maintenance window opens."
        )
        if not event.has_high_availability:
            actions.append(
                "Single-zone stateful instance detected: evaluate enabling regional HA prior to "
                "maintenance or schedule an explicit application maintenance page."
            )
        actions.append(
            "Verify database client connection pools handle brief TCP resets with exponential "
            "backoff and read-replica routing."
        )

    if "gke" in service or "kubernetes" in service:
        actions.append(
            "Audit PodDisruptionBudgets (PDBs), anti-affinity rules, and readiness probes so "
            "node drains do not violate service SLOs."
        )
        actions.append(
            "Validate surge upgrade capacity (CPU/IP quota in target subnet) and check "
            "deprecated Kubernetes API usage before control-plane/node-pool upgrade."
        )

    if "compute" in service or "gce" in service or "vm" in service:
        actions.append(
            "Verify hostMaintenance policy (`MIGRATE` vs `TERMINATE`) and ensure stateful disks "
            "have fresh snapshots prior to scheduled host event."
        )

    if "memorystore" in service or "redis" in service or "valkey" in service:
        actions.append(
            "Ensure application cache clients gracefully tolerate failover/cache-miss spikes "
            "without overloading origin databases."
        )

    if "interconnect" in service or "network" in service or "vpn" in service:
        actions.append(
            "Verify redundant BGP sessions across distinct metro availability domains and "
            "confirm automated failover routing before the interconnect window."
        )

    if not actions:
        actions.append(
            f"Confirm monitoring alerts, health checks, and on-call ownership for "
            f"{event.service_name} resource `{event.resource_name}` ahead of the window."
        )

    if tier in (ImpactTier.CRITICAL, ImpactTier.HIGH):
        actions.append(
            "Assign a named incident/change owner, publish stakeholder notice >= 72h in advance, "
            "and test rollback/failover procedures in staging first."
        )
    return actions


def classify_maintenance_event(
    event: RawMaintenanceEvent,
    *,
    reference_time: datetime | None = None,
) -> ClassifiedMaintenanceEvent:
    """Compute transparent impact classification and risk score for one maintenance event."""
    now = reference_time or datetime.now(timezone.utc)
    start_dt = _parse_utc_timestamp(event.scheduled_start_time)
    days_until_start = round((start_dt - now).total_seconds() / 86400.0, 2)

    score = 0
    rationale: list[str] = []

    env_pts = _ENV_WEIGHTS.get(event.environment_tier, 20)
    score += env_pts
    rationale.append(
        f"Environment tier '{event.environment_tier.value}' contributes +{env_pts} risk points."
    )

    disruption_pts = _DISRUPTION_WEIGHTS.get(event.expected_disruption_type, 18)
    score += disruption_pts
    rationale.append(
        f"Disruption profile '{event.expected_disruption_type}' contributes +{disruption_pts} points."
    )

    if event.is_stateful:
        score += 12
        rationale.append("Stateful workload increases blast radius (+12 points).")
        if not event.has_high_availability:
            score += 8
            rationale.append("No high-availability failover configured on stateful workload (+8 points).")

    if event.has_high_availability:
        score -= 12
        rationale.append("Regional HA / live-migration redundancy reduces outage risk (-12 points).")

    if event.maintenance_category == "INFRASTRUCTURE":
        score += 5
        rationale.append("Underlying INFRASTRUCTURE maintenance category adds +5 points.")

    if days_until_start <= 3.0:
        score += 15
        rationale.append(f"Imminent window ({days_until_start} days away <= 3d) adds +15 urgency points.")
    elif days_until_start <= 7.0:
        score += 10
        rationale.append(f"Near-term window ({days_until_start} days away <= 7d) adds +10 urgency points.")
    elif days_until_start <= 14.0:
        score += 5
        rationale.append(f"Upcoming window ({days_until_start} days away <= 14d) adds +5 urgency points.")

    if event.user_controllable and MaintenanceControlType.RESCHEDULE in event.available_controls:
        score -= 5
        rationale.append("Operator RESCHEDULE control available (-5 points).")

    bounded_score = max(0, min(100, score))
    tier = _score_to_tier(bounded_score)

    return ClassifiedMaintenanceEvent(
        event=event,
        impact_tier=tier,
        blast_radius_score=bounded_score,
        days_until_start=days_until_start,
        impact_rationale=rationale,
        immediate_pre_maintenance_actions=_immediate_actions_for_event(event, tier),
        recommended_control_action=_recommended_control_guidance(event, tier),
    )


def classify_maintenance_events(
    events: list[RawMaintenanceEvent],
    *,
    reference_utc_iso: str = "",
) -> list[ClassifiedMaintenanceEvent]:
    """Classify a batch of maintenance events and sort by descending risk score."""
    ref_dt = _parse_utc_timestamp(reference_utc_iso) if reference_utc_iso else None
    classified = [classify_maintenance_event(ev, reference_time=ref_dt) for ev in events]
    return sorted(
        classified,
        key=lambda item: (-item.blast_radius_score, item.days_until_start, item.event.project_id),
    )


def build_pre_maintenance_runbook(
    classified_event: ClassifiedMaintenanceEvent,
) -> PreMaintenanceRunbook:
    """Generate a tailored, time-phased pre-maintenance playbook with CLI commands."""
    ev = classified_event.event
    svc = ev.service_name.lower()
    short_resource = ev.resource_name.split("/")[-1]

    verification_cmds: list[str] = [
        (
            f"gcloud beta maintenance resource-maintenances list "
            f"--project={ev.project_id} --location={ev.location}"
        )
    ]
    mitigation_cmds: list[str] = []
    rollback_steps: list[str] = [
        "Monitor error budget burn rate, p99 latency, and Cloud Logging error spikes for 60 minutes.",
        "Escalate to Google Cloud Support with the maintenance event ID if unexpected degradation persists.",
    ]

    if "sql" in svc:
        verification_cmds.append(
            f"gcloud sql instances describe {short_resource} --project={ev.project_id} "
            f"--format='yaml(databaseVersion,settings.availabilityType,settings.maintenanceWindow)'"
        )
        mitigation_cmds.extend(
            [
                (
                    f"gcloud sql backups create --instance={short_resource} "
                    f"--project={ev.project_id} "
                    f"--description='Pre-maintenance backup for {ev.event_id}'"
                ),
                (
                    f"gcloud sql operations list --instance={short_resource} "
                    f"--project={ev.project_id} --limit=5"
                ),
            ]
        )
        rollback_steps.insert(
            0,
            f"If data/connectivity anomalies occur post-maintenance, evaluate PITR restore or "
            f"promote read replica for Cloud SQL instance `{short_resource}`.",
        )
    elif "gke" in svc or "kubernetes" in svc:
        verification_cmds.extend(
            [
                (
                    f"gcloud container clusters describe {short_resource} "
                    f"--location={ev.location} --project={ev.project_id} "
                    f"--format='yaml(currentMasterVersion,releaseChannel,maintenancePolicy)'"
                ),
                "kubectl get pdb --all-namespaces",
                "kubectl get events --all-namespaces --sort-by=.lastTimestamp | tail -n 30",
            ]
        )
        mitigation_cmds.append(
            f"gcloud container clusters get-credentials {short_resource} "
            f"--location={ev.location} --project={ev.project_id} && kubectl get nodes -o wide"
        )
        rollback_steps.insert(
            0,
            "Use GKE node-pool rollback or cordon/drain affected node pool if workload pods fail readiness.",
        )
    elif "compute" in svc or "gce" in svc:
        verification_cmds.append(
            f"gcloud compute instances describe {short_resource} "
            f"--zone={ev.location} --project={ev.project_id} "
            f"--format='yaml(scheduling,status,disks)'"
        )
        mitigation_cmds.append(
            f"gcloud compute disks snapshot {short_resource} "
            f"--zone={ev.location} --project={ev.project_id} "
            f"--snapshot-names={short_resource}-pre-maint"
        )
        rollback_steps.insert(
            0,
            "Restore disk from pre-maintenance snapshot or shift traffic via Managed Instance Group.",
        )
    elif "memorystore" in svc or "redis" in svc:
        verification_cmds.append(
            f"gcloud redis instances describe {short_resource} "
            f"--region={ev.location} --project={ev.project_id} "
            f"--format='yaml(tier,redisVersion,maintenancePolicy,maintenanceSchedule)'"
        )
        mitigation_cmds.append(
            f"gcloud redis instances export gs://YOUR_BACKUP_BUCKET/{short_resource}-pre-maint.rdb "
            f"{short_resource} --region={ev.location} --project={ev.project_id}"
        )
    elif "interconnect" in svc:
        verification_cmds.append(
            f"gcloud compute interconnects describe {short_resource} --project={ev.project_id}"
        )
        mitigation_cmds.append(
            f"gcloud compute routers get-status YOUR_CLOUD_ROUTER "
            f"--region={ev.location} --project={ev.project_id}"
        )

    timeline = {
        "T-14d_to_T-7d": [
            f"Review classified impact ({classified_event.impact_tier.value}, score {classified_event.blast_radius_score}/100) and assign change owner.",
            classified_event.recommended_control_action,
            "Validate staging/non-production counterpart against the same update or failover scenario.",
        ],
        "T-72h_to_T-24h": [
            "Notify dependent application owners and confirm change-calendar clearance.",
            *classified_event.immediate_pre_maintenance_actions,
        ],
        "T-1h_Pre_Flight": [
            "Confirm zero active P0/P1 incidents on dependent services.",
            "Execute pre-maintenance snapshots/backups and verify healthy synthetic probes.",
            "Verify on-call responder has access to dashboards and rollback commands.",
        ],
        "During_Window": [
            "Watch service availability SLOs, connection error rates, and Cloud Logging maintenance events.",
            "Avoid concurrent infrastructure deployments against the affected resource.",
        ],
        "Post_Maintenance_Verification": [
            "Confirm maintenance state transitioned to SUCCEEDED in Unified Maintenance API.",
            "Validate workload health checks, replication lag, and error rates return to baseline.",
            "Record lessons learned into long-term agent memory for future maintenance windows.",
        ],
    }

    comms = (
        f"[{classified_event.impact_tier.value}] Planned GCP Maintenance Notice — "
        f"Project: {ev.project_id} | Service: {ev.service_name} ({short_resource}) | "
        f"Window: {ev.scheduled_start_time} to {ev.scheduled_end_time or 'TBD'} | "
        f"Expected Disruption: {ev.expected_disruption_type}. "
        f"Preparation action: {classified_event.immediate_pre_maintenance_actions[0]}"
    )

    return PreMaintenanceRunbook(
        event_id=ev.event_id,
        project_id=ev.project_id,
        service_name=ev.service_name,
        resource_name=ev.resource_name,
        impact_tier=classified_event.impact_tier,
        summary=(
            f"Pre-maintenance runbook for {ev.service_name} resource '{short_resource}' in "
            f"project '{ev.project_id}' ({classified_event.impact_tier.value} impact)."
        ),
        timeline_checklist=timeline,
        verification_commands=verification_cmds,
        mitigation_commands=mitigation_cmds,
        rollback_and_contingency_plan=rollback_steps,
        communication_template=comms,
    )

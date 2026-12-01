"""Command-line interface for running deterministic org scans or interactive ADK sessions."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from typing import Any

from gcp_maintenance_agent.config.settings import get_settings
from gcp_maintenance_agent.observability.logging import configure_logging, get_logger
from gcp_maintenance_agent.observability.tracing import configure_tracing
from gcp_maintenance_agent.schemas.reports import CompoundRiskAlert, ExecutiveMaintenanceReport
from gcp_maintenance_agent.tools.deprecation_tools import (
    audit_gcp_platform_deprecations,
    audit_software_provider_deprecations,
)
from gcp_maintenance_agent.tools.discovery_tools import discover_gcp_organization_projects
from gcp_maintenance_agent.tools.maintenance_tools import (
    classify_maintenance_impact_batch,
    fetch_organization_service_health_events,
    fetch_project_upcoming_maintenances,
    generate_pre_maintenance_runbook,
)

logger = get_logger(__name__)


async def run_deterministic_org_scan(
    organization_id: str,
    *,
    lookahead_days: int = 90,
    reference_utc_iso: str = "",
) -> dict[str, Any]:
    """Execute the full organization scan pipeline deterministically without LLM latency.

    Useful for scheduled Cloud Run Jobs, CI regression verification, and JSON exports.
    """
    discovery = await discover_gcp_organization_projects(organization_id=organization_id)
    if discovery.get("status") != "success":
        return discovery

    projects = discovery["projects"]
    project_ids = [p["project_id"] for p in projects]
    project_envs = {p["project_id"]: p["environment_tier"] for p in projects}
    ref_date = reference_utc_iso[:10] if reference_utc_iso else ""

    maint_res, psh_res, gcp_dep_res, sw_dep_res = await asyncio.gather(
        fetch_project_upcoming_maintenances(
            project_ids=project_ids,
            lookahead_days=lookahead_days,
            project_environments=project_envs,
            reference_utc_iso=reference_utc_iso,
        ),
        fetch_organization_service_health_events(
            organization_id=organization_id,
            include_incidents=True,
        ),
        audit_gcp_platform_deprecations(
            project_ids=project_ids,
            project_environments=project_envs,
            reference_date_iso=ref_date,
        ),
        audit_software_provider_deprecations(
            organization_id=organization_id,
            project_ids=project_ids,
            project_environments=project_envs,
            reference_date_iso=ref_date,
        ),
    )

    combined_events = list(maint_res.get("events", [])) + list(psh_res.get("events", []))
    classified = await classify_maintenance_impact_batch(
        events=combined_events,
        reference_utc_iso=reference_utc_iso,
    )

    classified_events = classified.get("classified_events", [])
    runbooks = []
    for item in classified_events:
        if item["impact_tier"] in ("CRITICAL", "HIGH"):
            rb = await generate_pre_maintenance_runbook(classified_event=item)
            if rb.get("status") == "success":
                runbooks.append(rb["runbook"])

    gcp_deps = gcp_dep_res.get("findings", [])
    sw_deps = sw_dep_res.get("findings", [])

    # Detect compound risks: resources with BOTH upcoming maintenance AND flagged deprecation.
    dep_by_resource = {
        f["resource_name"]: f
        for f in (*gcp_deps, *sw_deps)
        if f.get("flagged_for_action")
    }
    compound_alerts: list[CompoundRiskAlert] = []
    for item in classified_events:
        res_name = item["event"]["resource_name"]
        matched_dep = dep_by_resource.get(res_name)
        if matched_dep is not None:
            compound_alerts.append(
                CompoundRiskAlert(
                    project_id=item["event"]["project_id"],
                    resource_name=res_name,
                    risk_title=(
                        f"Compound Maintenance + {matched_dep['source_type']} Deprecation Risk"
                    ),
                    combined_severity="CRITICAL",
                    explanation=(
                        f"Resource `{res_name}` faces {item['impact_tier']} maintenance on "
                        f"{item['event']['scheduled_start_time']} while running "
                        f"{matched_dep['product_or_api']} ({matched_dep['lifecycle_status']})."
                    ),
                    recommended_unified_action=(
                        f"Combine preparation into a planned upgrade to "
                        f"{matched_dep['recommended_target_version']} after human approval."
                    ),
                )
            )

    warnings = [
        f"Project '{pid}': {msg}"
        for pid, msg in {
            **maint_res.get("project_errors", {}),
            **gcp_dep_res.get("project_errors", {}),
        }.items()
    ]

    report = ExecutiveMaintenanceReport(
        organization_id=organization_id,
        generated_at_utc=reference_utc_iso or datetime.now(timezone.utc).isoformat(),
        total_projects_scanned=len(project_ids),
        executive_summary=(
            f"Scanned {len(project_ids)} active GCP projects across organization "
            f"{organization_id}. Classified {len(classified_events)} upcoming maintenance "
            f"events, {len(gcp_deps)} GCP platform deprecations, and {len(sw_deps)} "
            f"software-provider/managed-runtime deprecation findings."
        ),
        maintenance_counts_by_impact=classified.get("counts_by_impact_tier", {}),
        prioritized_maintenances=classified_events,
        pre_maintenance_runbooks=runbooks,
        gcp_platform_deprecations=gcp_deps,
        software_provider_deprecations=sw_deps,
        compound_risk_alerts=compound_alerts,
        recommended_hitl_actions=[
            (
                f"Propose rescheduling or on-demand validation for {item['event']['service_name']} "
                f"maintenance '{item['event']['event_id']}' in '{item['event']['project_id']}' "
                "(requires explicit human confirmation)."
            )
            for item in classified_events
            if item["impact_tier"] in ("CRITICAL", "HIGH") and item["event"]["user_controllable"]
        ],
        partial_scan_warnings=warnings,
    )
    return report.model_dump(mode="json")


async def run_agent_prompt(prompt: str, *, user_id: str, session_id: str | None = None) -> str:
    """Invoke the full multi-agent ADK Runner for a conversational request."""
    from google.genai import types

    from gcp_maintenance_agent.app import build_runner

    settings = get_settings()
    runner, memory_manager = build_runner(settings=settings)
    try:
        session = await runner.session_service.create_session(
            app_name=settings.app_name,
            user_id=user_id,
            session_id=session_id,
        )
        content = types.Content(role="user", parts=[types.Part(text=prompt)])
        final_chunks: list[str] = []
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session.id,
            new_message=content,
        ):
            if event.is_final_response() and event.content and event.content.parts:
                for part in event.content.parts:
                    if getattr(part, "text", None):
                        final_chunks.append(part.text)
        return "\n".join(final_chunks)
    finally:
        await memory_manager.flush(timeout=10.0)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting `scan` and `ask` subcommands."""
    settings = get_settings()
    configure_tracing(settings)
    configure_logging(settings)

    parser = argparse.ArgumentParser(
        prog="gcp-maintenance-agent",
        description="GCP Organization Maintenance Impact Classifier & Dual Deprecation Auditor.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan_parser = subparsers.add_parser(
        "scan",
        help="Run a deterministic JSON maintenance & deprecation audit across an entire GCP org.",
    )
    scan_parser.add_argument(
        "--org-id",
        default=settings.gcp_organization_id,
        required=not bool(settings.gcp_organization_id),
        help="Numeric GCP Organization ID.",
    )
    scan_parser.add_argument(
        "--lookahead-days",
        type=int,
        default=settings.maintenance_lookahead_days,
        help="Maintenance lookahead horizon in days.",
    )

    ask_parser = subparsers.add_parser(
        "ask",
        help="Send a prompt to the multi-agent ADK coordinator.",
    )
    ask_parser.add_argument("prompt", help="Natural-language request for the agent.")
    ask_parser.add_argument("--user-id", default="sre-operator", help="Session user identifier.")

    args = parser.parse_args(argv)

    if args.command == "scan":
        result = asyncio.run(
            run_deterministic_org_scan(
                organization_id=args.org_id,
                lookahead_days=args.lookahead_days,
            )
        )
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
        return 0 if result.get("status") != "error" else 1

    if args.command == "ask":
        response_text = asyncio.run(run_agent_prompt(args.prompt, user_id=args.user_id))
        sys.stdout.write(response_text + "\n")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

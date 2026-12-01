"""Coordinator and Sequential/Parallel ADK workflow hierarchy."""

from __future__ import annotations

from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.tools.preload_memory_tool import PreloadMemoryTool
from google.genai import types

from gcp_maintenance_agent.agents.specialists import (
    build_discovery_agent,
    build_gcp_deprecation_auditor_agent,
    build_maintenance_classifier_agent,
    build_runbook_grounding_tool,
    build_self_evaluation_critic_agent,
    build_software_deprecation_auditor_agent,
    build_synthesis_and_remediation_agent,
)
from gcp_maintenance_agent.config.model_router import ModelRouter, TaskComplexity
from gcp_maintenance_agent.config.settings import AgentSettings, get_settings
from gcp_maintenance_agent.prompts.constitution import COORDINATOR_CONSTITUTION
from gcp_maintenance_agent.tools.hitl_remediation_tools import (
    create_maintenance_remediation_ticket_tool,
    reschedule_gcp_maintenance_window_tool,
    trigger_on_demand_gcp_maintenance_tool,
)
from gcp_maintenance_agent.tools.maintenance_tools import generate_pre_maintenance_runbook


def build_org_audit_pipeline(
    settings: AgentSettings | None = None,
    router: ModelRouter | None = None,
) -> SequentialAgent:
    """Assemble the 4-stage Sequential + Parallel organization audit workflow.

    Stage 1 (Flash): Organization project discovery across folders.
    Stage 2 (ParallelAgent, 3x Flash): Concurrent maintenance impact classification,
        GCP platform deprecation audit, and software-provider EOL audit.
    Stage 3 (Pro): Cross-project synthesis, compound risk detection, and runbooks.
    Stage 4 (Flash temp=0.0): Automated self-evaluation rubric judge.
    """
    cfg = settings or get_settings()
    active_router = router or ModelRouter(settings=cfg)

    parallel_auditors = ParallelAgent(
        name="parallel_collection_and_audit_stage",
        description=(
            "Concurrently scans all discovered projects for upcoming maintenance events, "
            "GCP platform deprecations, and upstream software-provider deprecations."
        ),
        sub_agents=[
            build_maintenance_classifier_agent(router=active_router),
            build_gcp_deprecation_auditor_agent(router=active_router),
            build_software_deprecation_auditor_agent(router=active_router),
        ],
    )

    return SequentialAgent(
        name="org_maintenance_audit_pipeline",
        description=(
            "End-to-end organization audit workflow: discovers all active projects, "
            "runs parallel maintenance & dual-source deprecation audits, synthesizes "
            "pre-maintenance recommendations, and runs inline self-evaluation."
        ),
        sub_agents=[
            build_discovery_agent(router=active_router),
            parallel_auditors,
            build_synthesis_and_remediation_agent(settings=cfg, router=active_router),
            build_self_evaluation_critic_agent(router=active_router),
        ],
    )


def build_root_coordinator(
    settings: AgentSettings | None = None,
    router: ModelRouter | None = None,
) -> LlmAgent:
    """Build the root Coordinator LlmAgent orchestrating audits, memory, and HITL mutations."""
    cfg = settings or get_settings()
    active_router = router or ModelRouter(settings=cfg)
    decision = active_router.route_for_role(TaskComplexity.REASONING)

    coordinator_tools: list[object] = [
        PreloadMemoryTool(),
        generate_pre_maintenance_runbook,
        reschedule_gcp_maintenance_window_tool(),
        trigger_on_demand_gcp_maintenance_tool(),
        create_maintenance_remediation_ticket_tool(),
    ]
    grounding_tool = build_runbook_grounding_tool(settings=cfg, router=active_router)
    if grounding_tool is not None:
        coordinator_tools.append(grounding_tool)

    return LlmAgent(
        name="maintenance_operations_coordinator",
        model=decision.model_name,
        description=(
            "Root SRE coordinator for GCP organization maintenance classification, "
            "pre-maintenance runbooks, dual GCP/software-provider deprecation auditing, "
            "and human-confirmed remediation operations."
        ),
        instruction=COORDINATOR_CONSTITUTION,
        sub_agents=[build_org_audit_pipeline(settings=cfg, router=active_router)],
        tools=coordinator_tools,  # type: ignore[arg-type]
        generate_content_config=types.GenerateContentConfig(
            temperature=decision.temperature,
        ),
    )

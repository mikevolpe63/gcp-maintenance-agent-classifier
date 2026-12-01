"""Specialist ADK LlmAgents with strategic Gemini Flash/Pro model routing."""

from __future__ import annotations

from google.adk.agents import LlmAgent
from google.adk.tools import AgentTool
from google.genai import types

from gcp_maintenance_agent.config.model_router import ModelRouter, TaskComplexity
from gcp_maintenance_agent.config.settings import AgentSettings, get_settings
from gcp_maintenance_agent.memory.session_factory import create_runbook_search_tool
from gcp_maintenance_agent.prompts.constitution import (
    DISCOVERY_AGENT_INSTRUCTION,
    GCP_DEPRECATION_AUDITOR_INSTRUCTION,
    MAINTENANCE_CLASSIFIER_INSTRUCTION,
    SELF_EVALUATION_CRITIC_INSTRUCTION,
    SOFTWARE_DEPRECATION_AUDITOR_INSTRUCTION,
    SYNTHESIS_AND_REMEDIATION_INSTRUCTION,
)
from gcp_maintenance_agent.schemas.reports import SelfEvaluationVerdict
from gcp_maintenance_agent.tools.deprecation_tools import (
    audit_gcp_platform_deprecations,
    audit_software_provider_deprecations,
)
from gcp_maintenance_agent.tools.discovery_tools import (
    discover_gcp_organization_projects,
)
from gcp_maintenance_agent.tools.maintenance_tools import (
    classify_maintenance_impact_batch,
    fetch_organization_service_health_events,
    fetch_project_upcoming_maintenances,
    generate_pre_maintenance_runbook,
)


def build_discovery_agent(router: ModelRouter | None = None) -> LlmAgent:
    """Fast Flash agent that discovers every active project across a GCP organization."""
    decision = (router or ModelRouter()).route_for_role(TaskComplexity.FAST)
    return LlmAgent(
        name="org_discovery_agent",
        model=decision.model_name,
        description=(
            "Recursively discovers all active GCP projects across an organization and "
            "categorizes them by environment criticality."
        ),
        instruction=DISCOVERY_AGENT_INSTRUCTION,
        tools=[discover_gcp_organization_projects],
        output_key="discovered_projects",
        generate_content_config=types.GenerateContentConfig(
            temperature=decision.temperature,
        ),
    )


def build_maintenance_classifier_agent(router: ModelRouter | None = None) -> LlmAgent:
    """Fast Flash agent collecting Unified Maintenance + PSH events and classifying impact."""
    decision = (router or ModelRouter()).route_for_role(TaskComplexity.FAST)
    return LlmAgent(
        name="maintenance_collector_and_classifier_agent",
        model=decision.model_name,
        description=(
            "Loops across all discovered GCP projects to collect upcoming Unified "
            "Maintenance and Personalized Service Health events, scores blast radius, "
            "and generates pre-maintenance runbooks for CRITICAL/HIGH events."
        ),
        instruction=MAINTENANCE_CLASSIFIER_INSTRUCTION,
        tools=[
            fetch_project_upcoming_maintenances,
            fetch_organization_service_health_events,
            classify_maintenance_impact_batch,
            generate_pre_maintenance_runbook,
        ],
        output_key="classified_maintenances",
        generate_content_config=types.GenerateContentConfig(
            temperature=decision.temperature,
        ),
    )


def build_gcp_deprecation_auditor_agent(router: ModelRouter | None = None) -> LlmAgent:
    """Fast Flash agent auditing GCP-native platform, API, and service deprecations."""
    decision = (router or ModelRouter()).route_for_role(TaskComplexity.FAST)
    return LlmAgent(
        name="gcp_deprecation_auditor_agent",
        model=decision.model_name,
        description=(
            "Audits GCP platform and API deprecations via Cloud Recommender "
            "(google.cloud.deprecation.GeneralRecommender) across all org projects."
        ),
        instruction=GCP_DEPRECATION_AUDITOR_INSTRUCTION,
        tools=[audit_gcp_platform_deprecations],
        output_key="gcp_deprecations",
        generate_content_config=types.GenerateContentConfig(
            temperature=decision.temperature,
        ),
    )


def build_software_deprecation_auditor_agent(router: ModelRouter | None = None) -> LlmAgent:
    """Fast Flash agent auditing upstream software-provider EOL cycles across workloads."""
    decision = (router or ModelRouter()).route_for_role(TaskComplexity.FAST)
    return LlmAgent(
        name="software_deprecation_auditor_agent",
        model=decision.model_name,
        description=(
            "Inventories databases, Kubernetes versions, language runtimes, and OS images "
            "via Cloud Asset Inventory and flags upstream software-provider EOL risks."
        ),
        instruction=SOFTWARE_DEPRECATION_AUDITOR_INSTRUCTION,
        tools=[audit_software_provider_deprecations],
        output_key="software_deprecations",
        generate_content_config=types.GenerateContentConfig(
            temperature=decision.temperature,
        ),
    )


def build_runbook_grounding_tool(
    settings: AgentSettings | None = None,
    router: ModelRouter | None = None,
) -> AgentTool | None:
    """Wrap VertexAiSearchTool in an isolated AgentTool to avoid Gemini mixed-tool conflicts."""
    search_tool = create_runbook_search_tool(settings=settings)
    if search_tool is None:
        return None
    decision = (router or ModelRouter()).route_for_role(TaskComplexity.FAST)
    search_agent = LlmAgent(
        name="org_runbook_search_agent",
        model=decision.model_name,
        description=(
            "Searches the organization's Vertex AI Search SRE runbook repository for "
            "service-specific failover, backup, and change-management procedures."
        ),
        instruction=(
            "Search the configured Vertex AI Search data store and return concise, "
            "grounded operational runbook excerpts relevant to the queried GCP service."
        ),
        tools=[search_tool],
    )
    return AgentTool(agent=search_agent)


def build_synthesis_and_remediation_agent(
    settings: AgentSettings | None = None,
    router: ModelRouter | None = None,
) -> LlmAgent:
    """High-reasoning Pro agent synthesizing cross-project blast radius and remediation plans."""
    cfg = settings or get_settings()
    active_router = router or ModelRouter(settings=cfg)
    decision = active_router.route_for_role(TaskComplexity.REASONING)

    tools = []
    grounding_tool = build_runbook_grounding_tool(settings=cfg, router=active_router)
    if grounding_tool is not None:
        tools.append(grounding_tool)

    return LlmAgent(
        name="remediation_and_synthesis_agent",
        model=decision.model_name,
        description=(
            "Synthesizes classified upcoming maintenance events, compound deprecation "
            "risks, pre-maintenance playbooks, and HITL action proposals using Gemini Pro."
        ),
        instruction=SYNTHESIS_AND_REMEDIATION_INSTRUCTION,
        tools=tools,
        output_key="final_advisory_report",
        generate_content_config=types.GenerateContentConfig(
            temperature=decision.temperature,
        ),
    )


def build_self_evaluation_critic_agent(router: ModelRouter | None = None) -> LlmAgent:
    """Deterministic self-evaluation judge validating report quality, grounding, and policy."""
    decision = (router or ModelRouter()).route_for_role(TaskComplexity.EVALUATION)
    return LlmAgent(
        name="self_evaluation_critic_agent",
        model=decision.model_name,
        description=(
            "Evaluates the final advisory report against completeness, dual deprecation "
            "attribution, HITL safety, and PII hygiene criteria using a strict schema."
        ),
        instruction=SELF_EVALUATION_CRITIC_INSTRUCTION,
        output_schema=SelfEvaluationVerdict,
        output_key="self_eval_verdict",
        generate_content_config=types.GenerateContentConfig(
            temperature=decision.temperature,
        ),
    )

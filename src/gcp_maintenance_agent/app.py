"""ADK App container wiring compaction, context caching, resumability, plugins, and telemetry."""

from __future__ import annotations

from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps import App, ResumabilityConfig
from google.adk.apps.app import EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.models import Gemini
from google.adk.runners import Runner

from gcp_maintenance_agent.agents.coordinator import build_root_coordinator
from gcp_maintenance_agent.config.model_router import ModelRouter, TaskComplexity
from gcp_maintenance_agent.config.settings import AgentSettings, get_settings
from gcp_maintenance_agent.memory.async_memory_manager import AsyncMemoryManager
from gcp_maintenance_agent.memory.session_factory import (
    create_memory_service,
    create_session_service,
)
from gcp_maintenance_agent.observability.logging import configure_logging
from gcp_maintenance_agent.observability.tracing import configure_tracing
from gcp_maintenance_agent.plugins.error_recovery_plugin import GuidedErrorRecoveryPlugin
from gcp_maintenance_agent.plugins.guardrails_plugin import (
    ModelArmorAndSelfEvalGuardrailPlugin,
)
from gcp_maintenance_agent.plugins.memory_plugin import AsyncMemoryConsolidationPlugin
from gcp_maintenance_agent.plugins.observability_plugin import ObservabilityAndAuditPlugin
from gcp_maintenance_agent.security.pii_redactor import PiiRedactor


def build_adk_app(
    settings: AgentSettings | None = None,
    *,
    memory_manager: AsyncMemoryManager | None = None,
) -> App:
    """Create the production ADK App with compaction, caching, HITL resumability, and plugins."""
    cfg = settings or get_settings()
    configure_tracing(cfg)
    redactor = PiiRedactor(settings=cfg)
    configure_logging(cfg, redactor=redactor)

    router = ModelRouter(settings=cfg)
    root_agent = build_root_coordinator(settings=cfg, router=router)

    compaction_model = router.route_for_role(TaskComplexity.COMPACTION).model_name
    summarizer = LlmEventSummarizer(llm=Gemini(model=compaction_model))

    active_memory_manager = memory_manager or AsyncMemoryManager(redactor=redactor)

    return App(
        name=cfg.app_name,
        root_agent=root_agent,
        plugins=[
            ObservabilityAndAuditPlugin(settings=cfg, redactor=redactor),
            ModelArmorAndSelfEvalGuardrailPlugin(settings=cfg, redactor=redactor),
            GuidedErrorRecoveryPlugin(),
            AsyncMemoryConsolidationPlugin(memory_manager=active_memory_manager),
        ],
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=cfg.compaction_interval,
            overlap_size=cfg.compaction_overlap_size,
            token_threshold=cfg.compaction_token_threshold,
            event_retention_size=cfg.event_retention_size,
            summarizer=summarizer,
        ),
        context_cache_config=ContextCacheConfig(
            min_tokens=cfg.context_cache_min_tokens,
            ttl_seconds=cfg.context_cache_ttl_seconds,
            cache_intervals=cfg.context_cache_intervals,
        ),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )


def build_runner(
    settings: AgentSettings | None = None,
    *,
    memory_manager: AsyncMemoryManager | None = None,
) -> tuple[Runner, AsyncMemoryManager]:
    """Build a configured ADK Runner backed by persistent sessions and Memory Bank."""
    cfg = settings or get_settings()
    redactor = PiiRedactor(settings=cfg)
    active_memory_manager = memory_manager or AsyncMemoryManager(redactor=redactor)
    adk_app = build_adk_app(settings=cfg, memory_manager=active_memory_manager)

    runner = Runner(
        app=adk_app,
        session_service=create_session_service(settings=cfg),
        memory_service=create_memory_service(settings=cfg),
    )
    return runner, active_memory_manager

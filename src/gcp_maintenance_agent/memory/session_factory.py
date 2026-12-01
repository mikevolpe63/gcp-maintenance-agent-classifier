"""Factory for persistent ADK SessionService, MemoryService, and Vertex AI Search grounding.

Supports:
- Production Vertex AI Agent Engine: `VertexAiSessionService` + `VertexAiMemoryBankService`
- Self-hosted Cloud Run / local persistent SQL: `DatabaseSessionService` (Cloud SQL Postgres
  via Secret Manager or local SQLite)
- Optional `VertexAiSearchTool` for enterprise SRE runbook grounding
"""

from __future__ import annotations

from typing import Any

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings
from gcp_maintenance_agent.observability.logging import get_logger
from gcp_maintenance_agent.security.secret_manager import SecretManagerProvider

logger = get_logger(__name__)


def create_session_service(
    settings: AgentSettings | None = None,
    secret_provider: SecretManagerProvider | None = None,
) -> Any:
    """Instantiate the configured persistent ADK session backend."""
    cfg = settings or get_settings()

    if cfg.session_backend == "vertex_ai":
        if not cfg.agent_engine_id:
            raise ValueError(
                "AGENT_ENGINE_ID must be set when SESSION_BACKEND='vertex_ai'."
            )
        from google.adk.sessions import VertexAiSessionService

        logger.info(
            "session_service_initialized",
            backend="vertex_ai",
            project=cfg.google_cloud_project,
            location=cfg.google_cloud_location,
            agent_engine_id=cfg.agent_engine_id,
        )
        return VertexAiSessionService(
            project=cfg.google_cloud_project,
            location=cfg.google_cloud_location,
            agent_engine_id=cfg.agent_engine_id,
        )

    if cfg.session_backend == "database":
        from google.adk.sessions import DatabaseSessionService

        db_url = cfg.session_database_url
        if cfg.environment in ("staging", "production"):
            provider = secret_provider or SecretManagerProvider(settings=cfg)
            db_url = provider.get_secret(cfg.session_db_url_secret_id)

        logger.info(
            "session_service_initialized",
            backend="database",
            environment=cfg.environment,
            uses_secret_manager=cfg.environment in ("staging", "production"),
        )
        return DatabaseSessionService(db_url=db_url)

    from google.adk.sessions import InMemorySessionService

    logger.warning(
        "session_service_initialized",
        backend="memory",
        note="Ephemeral session storage enabled; use 'vertex_ai' or 'database' in production.",
    )
    return InMemorySessionService()


def create_memory_service(settings: AgentSettings | None = None) -> Any:
    """Instantiate the configured long-term ADK memory backend (Vertex AI Memory Bank)."""
    cfg = settings or get_settings()

    if cfg.memory_backend == "vertex_ai_memory_bank":
        if not cfg.agent_engine_id:
            raise ValueError(
                "AGENT_ENGINE_ID must be set when MEMORY_BACKEND='vertex_ai_memory_bank'."
            )
        from google.adk.memory import VertexAiMemoryBankService

        logger.info(
            "memory_service_initialized",
            backend="vertex_ai_memory_bank",
            project=cfg.google_cloud_project,
            location=cfg.google_cloud_location,
            agent_engine_id=cfg.agent_engine_id,
        )
        return VertexAiMemoryBankService(
            project=cfg.google_cloud_project,
            location=cfg.google_cloud_location,
            agent_engine_id=cfg.agent_engine_id,
        )

    from google.adk.memory import InMemoryMemoryService

    logger.info("memory_service_initialized", backend="in_memory")
    return InMemoryMemoryService()


def create_runbook_search_tool(settings: AgentSettings | None = None) -> Any | None:
    """Create an optional VertexAiSearchTool grounded on organizational SRE runbooks."""
    cfg = settings or get_settings()
    if not cfg.vertex_ai_search_data_store_id:
        return None

    from google.adk.tools import VertexAiSearchTool

    logger.info(
        "vertex_ai_search_grounding_enabled",
        data_store_id=cfg.vertex_ai_search_data_store_id,
    )
    return VertexAiSearchTool(data_store_id=cfg.vertex_ai_search_data_store_id)

"""ADK BasePlugin triggering non-blocking async memory consolidation after coordinator turns."""

from __future__ import annotations

from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

from gcp_maintenance_agent.memory.async_memory_manager import AsyncMemoryManager


class AsyncMemoryConsolidationPlugin(BasePlugin):
    """Schedules background Memory Bank writes without blocking user-facing agent responses."""

    def __init__(
        self,
        memory_manager: AsyncMemoryManager | None = None,
        *,
        target_agent_names: set[str] | None = None,
    ) -> None:
        super().__init__(name="async_memory_consolidation_plugin")
        self.memory_manager = memory_manager or AsyncMemoryManager()
        self._target_agent_names = target_agent_names or {
            "maintenance_operations_coordinator",
            "remediation_and_synthesis_agent",
        }

    async def after_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> types.Content | None:
        """Schedule asynchronous PII-scrubbed memory consolidation when target agents finish."""
        agent_name = getattr(agent, "name", "")
        if agent_name not in self._target_agent_names:
            return None

        inv_ctx: Any = getattr(callback_context, "_invocation_context", None)
        memory_service = getattr(inv_ctx, "memory_service", None) if inv_ctx is not None else None
        session = getattr(inv_ctx, "session", None) if inv_ctx is not None else None
        session_id = str(getattr(session, "id", "unknown")) if session is not None else "unknown"

        self.memory_manager.schedule_session_consolidation(
            memory_service=memory_service,
            session=session,
            session_id=session_id,
            agent_name=agent_name,
        )
        return None

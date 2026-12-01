"""ADK BasePlugin translating unexpected tool exceptions into LLM recovery instructions."""

from __future__ import annotations

from typing import Any

from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from gcp_maintenance_agent.observability.logging import get_logger
from gcp_maintenance_agent.tools.validation import build_guided_error

logger = get_logger(__name__)


class GuidedErrorRecoveryPlugin(BasePlugin):
    """Prevents uncaught tool exceptions from crashing the agent turn."""

    def __init__(self) -> None:
        super().__init__(name="guided_error_recovery_plugin")

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Convert any uncaught exception into a structured ToolErrorResponse for the LLM."""
        tool_name = getattr(tool, "name", str(tool))
        logger.warning(
            "guided_error_recovery_triggered",
            tool_name=tool_name,
            error_type=type(error).__name__,
        )
        return build_guided_error(
            error,
            tool_name=tool_name,
            context={"agent_name": getattr(tool_context, "agent_name", "")},
        )

"""Unit tests for Intent-vs-Outcome capture, structured logging, and payload compaction."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from gcp_maintenance_agent.config.settings import AgentSettings
from gcp_maintenance_agent.plugins.observability_plugin import ObservabilityAndAuditPlugin


@pytest.mark.asyncio
async def test_observability_plugin_captures_intent_and_outcome_and_compacts_large_payloads() -> None:
    """Verify before/after tool hooks pair action_id and compact oversized project lists."""
    settings = AgentSettings(max_tool_response_chars=2500)
    plugin = ObservabilityAndAuditPlugin(settings=settings)

    tool = SimpleNamespace(name="discover_gcp_organization_projects")
    tool_context = SimpleNamespace(
        agent_name="org_discovery_agent",
        invocation_id="inv-test-01",
        state={},
    )

    before_override = await plugin.before_tool_callback(
        tool=tool,  # type: ignore[arg-type]
        tool_args={"organization_id": "123456789012"},
        tool_context=tool_context,  # type: ignore[arg-type]
    )
    assert before_override is None
    assert "inv-test-01:discover_gcp_organization_projects" in plugin._inflight_tools

    large_result = {
        "status": "success",
        "projects": [
            {"project_id": f"workload-prod-{i:03d}", "labels": {"env": "prod", "tier": "mission-critical"}}
            for i in range(80)
        ],
    }
    after_override = await plugin.after_tool_callback(
        tool=tool,  # type: ignore[arg-type]
        tool_args={"organization_id": "123456789012"},
        tool_context=tool_context,  # type: ignore[arg-type]
        result=large_result,
    )

    # In-flight action must be finalized and large list truncated with full copy stashed in state.
    assert "inv-test-01:discover_gcp_organization_projects" not in plugin._inflight_tools
    assert after_override is not None
    assert len(after_override["projects"]) == 25
    assert "compaction_notice" in after_override
    assert "compacted_payload:discover_gcp_organization_projects" in tool_context.state

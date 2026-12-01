"""Unit tests for strict JSON schema validation and guided error recovery."""

from __future__ import annotations

import pytest

from gcp_maintenance_agent.config.settings import AgentSettings
from gcp_maintenance_agent.schemas.common import ErrorCode
from gcp_maintenance_agent.services.gcp_clients import GcpApiError
from gcp_maintenance_agent.tools.discovery_tools import discover_gcp_organization_projects
from gcp_maintenance_agent.tools.validation import build_guided_error


@pytest.mark.asyncio
async def test_invalid_org_id_returns_guided_recovery_instead_of_crashing() -> None:
    """Passing a malformed organization_id must return structured recovery instructions."""
    result = await discover_gcp_organization_projects(organization_id="organizations/not-numeric")

    assert result["status"] == "error"
    assert result["error_code"] == ErrorCode.INVALID_INPUT.value
    assert result["retryable"] is True
    assert len(result["recovery_instructions"]) >= 2
    assert "discover_gcp_organization_projects" in result["suggested_next_tools"]


def test_guided_error_for_disabled_api_includes_gcloud_enable_command() -> None:
    """Disabled GCP API errors must guide the LLM with the exact enablement command."""
    err = GcpApiError(
        "maintenance.googleapis.com disabled in payments-prod-01",
        code="API_NOT_ENABLED",
        missing_api="maintenance.googleapis.com",
    )
    payload = build_guided_error(err, tool_name="fetch_project_upcoming_maintenances")

    assert payload["error_code"] == ErrorCode.API_NOT_ENABLED.value
    assert any("gcloud services enable maintenance.googleapis.com" in s for s in payload["recovery_instructions"])


def test_settings_reject_hardcoded_api_key_patterns() -> None:
    """AgentSettings must reject raw API keys accidentally placed in secret ID fields."""
    fake_gcp_key = "AIza" + "A" * 35
    with pytest.raises(ValueError, match="raw credential or API key"):
        AgentSettings(ticketing_api_token_secret_id=fake_gcp_key)

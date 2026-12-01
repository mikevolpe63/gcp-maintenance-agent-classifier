"""Shared pytest fixtures configuring isolated offline test settings."""

from __future__ import annotations

import pytest

from gcp_maintenance_agent.config.settings import get_settings


@pytest.fixture(autouse=True)
def _offline_mock_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force deterministic mock GCP mode and disable external network/telemetry calls."""
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-agentops-project")
    monkeypatch.setenv("GCP_ORGANIZATION_ID", "123456789012")
    monkeypatch.setenv("USE_MOCK_GCP_DATA", "true")
    monkeypatch.setenv("ENABLE_ENDOFLIFE_LIVE_API", "false")
    monkeypatch.setenv("MODEL_ARMOR_ENABLED", "false")
    monkeypatch.setenv("DLP_ENABLED", "false")
    monkeypatch.setenv("OTEL_EXPORTER", "none")
    monkeypatch.setenv("SESSION_BACKEND", "memory")
    monkeypatch.setenv("MEMORY_BACKEND", "in_memory")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()

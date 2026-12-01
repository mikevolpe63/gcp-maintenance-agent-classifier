"""Unit tests for async memory consolidation, strategic model routing, and Secret Manager."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from gcp_maintenance_agent.config.model_router import ModelRouter, TaskComplexity
from gcp_maintenance_agent.config.settings import AgentSettings
from gcp_maintenance_agent.memory.async_memory_manager import AsyncMemoryManager
from gcp_maintenance_agent.security.secret_manager import (
    SecretAccessError,
    SecretManagerProvider,
)


def test_strategic_model_routing_selects_flash_vs_pro() -> None:
    """Fast discovery routes to Flash; reasoning & complex cross-project prompts route to Pro."""
    router = ModelRouter(
        settings=AgentSettings(
            fast_model_name="gemini-2.5-flash",
            reasoning_model_name="gemini-2.5-pro",
        )
    )
    assert router.route_for_role(TaskComplexity.FAST).model_name == "gemini-2.5-flash"
    assert router.route_for_role(TaskComplexity.REASONING).model_name == "gemini-2.5-pro"
    assert router.route_for_role(TaskComplexity.EVALUATION).temperature == 0.0

    dynamic = router.route_for_prompt(
        "Prioritize cross-project blast radius and build a zero-downtime failover migration plan."
    )
    assert dynamic.model_name == "gemini-2.5-pro"


@pytest.mark.asyncio
async def test_async_memory_manager_runs_non_blocking_and_scrubs_pii() -> None:
    """Memory consolidation executes asynchronously and scrubs PII before storing."""
    stored_sessions: list[object] = []

    class _SlowMemoryService:
        async def add_session_to_memory(self, session: object) -> None:
            await asyncio.sleep(0.05)
            stored_sessions.append(session)

    manager = AsyncMemoryManager()
    session = SimpleNamespace(
        id="sess-42",
        events=[
            SimpleNamespace(
                content=SimpleNamespace(
                    parts=[SimpleNamespace(text="Operator alice@example.com approved maintenance.")]
                )
            )
        ],
        state={"owner_email": "alice@example.com"},
    )

    task = manager.schedule_session_consolidation(
        memory_service=_SlowMemoryService(),
        session=session,
        session_id="sess-42",
        agent_name="maintenance_operations_coordinator",
    )
    assert task is not None
    # Non-blocking: immediately returns while background write is still running
    assert manager.pending_count == 1
    await manager.flush(timeout=5.0)
    assert manager.stats["completed"] == 1
    assert len(stored_sessions) == 1

    persisted: SimpleNamespace = stored_sessions[0]  # type: ignore[assignment]
    assert "[REDACTED_EMAIL]" in persisted.events[0].content.parts[0].text
    assert persisted.state["owner_email"] == "[REDACTED_EMAIL]"


def test_secret_manager_provider_fetches_and_caches_secret() -> None:
    """SecretManagerProvider fetches from Secret Manager client and caches within TTL."""
    calls = 0

    class _FakeSecretClient:
        def access_secret_version(self, *, request: dict[str, str]) -> object:
            nonlocal calls
            calls += 1
            return SimpleNamespace(
                payload=SimpleNamespace(data=b"live-secret-token-value")
            )

    settings = AgentSettings(environment="production", google_cloud_project="prod-host")
    provider = SecretManagerProvider(settings=settings, client=_FakeSecretClient())

    first = provider.get_secret("maintenance-agent-ticketing-token")
    second = provider.get_secret("maintenance-agent-ticketing-token")
    assert first == "live-secret-token-value"
    assert second == "live-secret-token-value"
    assert calls == 1

    # Production must NEVER fall back to raw local env variables.
    broken_provider = SecretManagerProvider(
        settings=settings,
        client=SimpleNamespace(
            access_secret_version=lambda **_kw: (_ for _ in ()).throw(RuntimeError("denied"))
        ),
    )
    with pytest.raises(SecretAccessError):
        broken_provider.get_secret("missing-secret", local_env_fallback="PATH")

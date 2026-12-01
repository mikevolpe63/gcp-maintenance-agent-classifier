"""Non-blocking asynchronous memory consolidation with Cloud DLP PII redaction.

Offloads expensive Memory Bank generation and consolidation to tracked background
`asyncio` tasks so conversational turns return immediately without UI blocking.
"""

from __future__ import annotations

import asyncio
import copy
from typing import Any

from gcp_maintenance_agent.observability.logging import get_logger
from gcp_maintenance_agent.observability.tracing import get_tracer
from gcp_maintenance_agent.security.pii_redactor import PiiRedactor

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class AsyncMemoryManager:
    """Coordinates non-blocking background memory writes with PII scrubbing and graceful flush."""

    def __init__(
        self,
        redactor: PiiRedactor | None = None,
        *,
        max_concurrent_jobs: int = 4,
    ) -> None:
        self._redactor = redactor or PiiRedactor()
        self._semaphore = asyncio.Semaphore(max_concurrent_jobs)
        self._pending_tasks: set[asyncio.Task[None]] = set()
        self._completed_count = 0
        self._failed_count = 0

    @property
    def pending_count(self) -> int:
        """Number of background memory consolidation tasks currently in flight."""
        return len(self._pending_tasks)

    @property
    def stats(self) -> dict[str, int]:
        """Return counters for pending, completed, and failed async memory jobs."""
        return {
            "pending": len(self._pending_tasks),
            "completed": self._completed_count,
            "failed": self._failed_count,
        }

    def schedule_session_consolidation(
        self,
        *,
        memory_service: Any,
        session: Any,
        session_id: str,
        agent_name: str,
    ) -> asyncio.Task[None] | None:
        """Enqueue background memory consolidation without blocking the calling agent turn."""
        if memory_service is None or session is None:
            return None

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning(
                "async_memory_no_running_loop",
                session_id=session_id,
                agent_name=agent_name,
            )
            return None

        task = loop.create_task(
            self._consolidate_session(
                memory_service=memory_service,
                session=session,
                session_id=session_id,
                agent_name=agent_name,
            ),
            name=f"memory-consolidate-{session_id}",
        )
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

        logger.info(
            "async_memory_consolidation_scheduled",
            session_id=session_id,
            agent_name=agent_name,
            pending_jobs=len(self._pending_tasks),
        )
        return task

    async def _consolidate_session(
        self,
        *,
        memory_service: Any,
        session: Any,
        session_id: str,
        agent_name: str,
    ) -> None:
        """Scrub PII from a deep copy of the session and persist it to Memory Bank."""
        async with self._semaphore:
            with tracer.start_as_current_span("memory.async_consolidate") as span:
                span.set_attribute("session.id", session_id)
                span.set_attribute("agent.name", agent_name)
                try:
                    sanitized_session = await self._scrub_session_copy(session)
                    add_method = getattr(memory_service, "add_session_to_memory", None)
                    if add_method is None:
                        logger.warning(
                            "memory_service_missing_add_method",
                            session_id=session_id,
                        )
                        return

                    result = add_method(sanitized_session)
                    if asyncio.iscoroutine(result):
                        await result

                    self._completed_count += 1
                    span.set_attribute("memory.status", "consolidated")
                    logger.info(
                        "async_memory_consolidation_completed",
                        session_id=session_id,
                        agent_name=agent_name,
                        completed_total=self._completed_count,
                    )
                except Exception as exc:
                    self._failed_count += 1
                    span.record_exception(exc)
                    span.set_attribute("memory.status", "failed")
                    logger.error(
                        "async_memory_consolidation_failed",
                        session_id=session_id,
                        agent_name=agent_name,
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                    )

    async def _scrub_session_copy(self, session: Any) -> Any:
        """Create a PII-redacted copy of session events/state prior to long-term storage."""
        try:
            cloned = copy.deepcopy(session)
        except Exception:
            cloned = session

        # Scrub free-text parts in ADK session events via Cloud DLP + local regex.
        events = getattr(cloned, "events", None)
        if isinstance(events, list):
            for event in events:
                content = getattr(event, "content", None)
                parts = getattr(content, "parts", None) if content is not None else None
                if isinstance(parts, list):
                    for part in parts:
                        text = getattr(part, "text", None)
                        if isinstance(text, str) and text:
                            scrubbed = await self._redactor.redact_text_async(text)
                            part.text = scrubbed.redacted_text

        # Scrub structured session state dictionary.
        state = getattr(cloned, "state", None)
        if isinstance(state, dict):
            scrubbed_state = self._redactor.redact_structure(state, use_dlp=False)
            state.clear()
            state.update(scrubbed_state)

        return cloned

    async def flush(self, timeout: float = 15.0) -> None:
        """Wait for all background memory consolidation tasks to finish during shutdown."""
        if not self._pending_tasks:
            return
        tasks = list(self._pending_tasks)
        logger.info("async_memory_flush_started", pending_jobs=len(tasks), timeout_s=timeout)
        done, pending = await asyncio.wait(tasks, timeout=timeout)
        for task in pending:
            task.cancel()
        logger.info(
            "async_memory_flush_finished",
            finished_jobs=len(done),
            cancelled_jobs=len(pending),
        )

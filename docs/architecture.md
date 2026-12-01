# Architecture Guide

## 1. Orchestration & Multi-Agent Patterns

Rather than using a single monolithic prompt, the system decomposes organization-wide cloud governance into specialized Google ADK agents:

| Agent | ADK Primitive | Routed Model | Output Key / Role |
| --- | --- | --- | --- |
| `maintenance_operations_coordinator` | `LlmAgent` | `gemini-2.5-pro` | Root coordinator, memory recall (`PreloadMemoryTool`), HITL remediation delegation |
| `org_maintenance_audit_pipeline` | `SequentialAgent` | N/A (workflow) | Deterministic 4-stage pipeline for full organization audits |
| `org_discovery_agent` | `LlmAgent` | `gemini-2.5-flash` | `discovered_projects` — recursive Resource Manager org/folder/project walk |
| `parallel_collection_and_audit_stage` | `ParallelAgent` | N/A (workflow) | Concurrent fan-out of maintenance, GCP deprecation, and software-provider auditors |
| `maintenance_collector_and_classifier_agent` | `LlmAgent` | `gemini-2.5-flash` | `classified_maintenances` — Unified Maintenance + PSH + blast-radius classification + runbooks |
| `gcp_deprecation_auditor_agent` | `LlmAgent` | `gemini-2.5-flash` | `gcp_deprecations` — `google.cloud.deprecation.GeneralRecommender` across org projects |
| `software_deprecation_auditor_agent` | `LlmAgent` | `gemini-2.5-flash` | `software_deprecations` — Cloud Asset Inventory + `endoflife.date` + curated vendor EOL catalog |
| `remediation_and_synthesis_agent` | `LlmAgent` | `gemini-2.5-pro` | `final_advisory_report` — cross-project synthesis, compound risk alerts, optional Vertex AI Search runbook grounding |
| `self_evaluation_critic_agent` | `LlmAgent` | `gemini-2.5-flash` (`temp=0.0`) | `self_eval_verdict` — strict `SelfEvaluationVerdict` quality & policy rubric judge |

## 2. Context Management, Compaction & Memory

- **Events Compaction**: Configured on `App` via `EventsCompactionConfig` (`compaction_interval=4`, `overlap_size=1`, `token_threshold=24000`, `event_retention_size=6`) backed by `LlmEventSummarizer(llm=Gemini(model="gemini-2.5-flash"))`.
- **Context Caching**: `ContextCacheConfig` (`min_tokens=2048`, `ttl_seconds=1800`, `cache_intervals=10`) caches the static Agent Constitution across multi-turn sessions.
- **Large Tool Payload Guard**: `ObservabilityAndAuditPlugin.after_tool_callback` truncates oversized raw payloads (> 28,000 chars) to the highest-priority 25 entries while stashing the complete dataset in session state (`state["compacted_payload:<tool>"]`).
- **Persistent Sessions**: Uses `VertexAiSessionService` in Vertex AI Agent Engine deployments or `DatabaseSessionService` (Cloud SQL PostgreSQL via Secret Manager / local SQLite).
- **Non-Blocking Async Memory**: `AsyncMemoryConsolidationPlugin.after_agent_callback` schedules `AsyncMemoryManager.schedule_session_consolidation(...)` as a background `asyncio.Task` that runs Cloud DLP PII redaction before writing to `VertexAiMemoryBankService`.

## 3. Observability: Intent vs. Outcome & OpenTelemetry

Every model call and tool invocation emits paired Cloud Logging JSON records correlated by `action_id` and OpenTelemetry `trace_id`/`span_id`:

1. **Intent** (`event_type="agent_action_intent"`): Logged in `before_tool_callback` / `before_model_callback` with redacted intended arguments and HITL requirement flag.
2. **Outcome** (`event_type="agent_action_outcome"`): Logged in `after_tool_callback` / `on_tool_error_callback` / `after_model_callback` with `outcome_status`, `intent_matched_outcome`, token counts, and `duration_ms`.
3. **Distributed Tracing**: `configure_tracing()` exports linked spans (`llm.generate.*`, `tool.execute.*`, `gcp.org.discover_projects`, `gcp.maintenance.fetch_all_projects`, `gcp.recommender.fetch_deprecations`, `guardrail.*`, `memory.async_consolidate`) to Google Cloud Trace or OTLP.

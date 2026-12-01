"""Typed application settings with strict secret-hygiene validation.

All sensitive credentials (ticketing tokens, webhook URLs, database passwords)
are referenced by Google Cloud Secret Manager secret IDs rather than raw values.
Google Cloud API calls rely on Application Default Credentials / Workload Identity.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SECRET_LEAK_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{35}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]+ PRIVATE KEY-----"),
    re.compile(r"ghp_[A-Za-z0-9]{36}"),
)


class AgentSettings(BaseSettings):
    """Runtime settings for the GCP Maintenance & Deprecation Classifier Agent."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Deployment environment
    environment: Literal["local", "staging", "production"] = Field(
        default="local",
        description="Execution environment controlling strictness of cloud integrations.",
    )
    app_name: str = Field(
        default="gcp_maintenance_classifier",
        description="ADK application name used for session partitioning and telemetry.",
    )

    # GCP host project & target organization
    google_cloud_project: str = Field(
        default="my-agentops-host-project",
        description="GCP host project for Vertex AI, DLP, Model Armor, and Secret Manager.",
    )
    google_cloud_location: str = Field(
        default="us-central1",
        description="GCP region for Vertex AI, Model Armor, and Cloud Run.",
    )
    google_genai_use_vertexai: bool = Field(
        default=True,
        description="Use Vertex AI endpoint via ADC instead of raw Gemini API keys.",
    )
    gcp_organization_id: str = Field(
        default="",
        description="Default numeric GCP Organization ID to audit when omitted in prompts.",
    )

    # Strategic model routing
    fast_model_name: str = Field(
        default="gemini-2.5-flash",
        description="Low-latency Gemini model for discovery, ingestion, and compaction.",
    )
    reasoning_model_name: str = Field(
        default="gemini-2.5-pro",
        description="High-reasoning Gemini model for risk synthesis and remediation planning.",
    )
    eval_model_name: str = Field(
        default="gemini-2.5-flash",
        description="Deterministic model for inline self-evaluation guardrails.",
    )

    # Persistent sessions & long-term memory
    session_backend: Literal["vertex_ai", "database", "memory"] = Field(
        default="database",
        description="Session persistence backend: Vertex AI Agent Engine, SQL DB, or memory.",
    )
    session_database_url: str = Field(
        default="sqlite+aiosqlite:///./.adk_sessions.db",
        description="SQLAlchemy async URL used when session_backend='database' in local dev.",
    )
    session_db_url_secret_id: str = Field(
        default="maintenance-agent-session-db-url",
        description="Secret Manager secret ID holding the production Cloud SQL DSN.",
    )
    agent_engine_id: str = Field(
        default="",
        description="Vertex AI Agent Engine ID for VertexAiSessionService and Memory Bank.",
    )
    memory_backend: Literal["vertex_ai_memory_bank", "in_memory"] = Field(
        default="in_memory",
        description="Long-term memory backend used for cross-session organizational recall.",
    )
    vertex_ai_search_data_store_id: str = Field(
        default="",
        description=(
            "Optional full Vertex AI Search data store resource name for grounding "
            "recommendations in organization-specific SRE runbooks."
        ),
    )

    # Context compaction & caching
    compaction_interval: int = Field(
        default=4,
        ge=1,
        le=50,
        description="Number of turns between sliding-window ADK event compactions.",
    )
    compaction_overlap_size: int = Field(
        default=1,
        ge=0,
        le=10,
        description="Number of trailing events retained across compaction boundaries.",
    )
    compaction_token_threshold: int = Field(
        default=24000,
        ge=1000,
        le=500000,
        description="Token budget threshold triggering event history summarization.",
    )
    event_retention_size: int = Field(
        default=6,
        ge=1,
        le=50,
        description="Minimum number of recent events preserved verbatim during compaction.",
    )
    context_cache_min_tokens: int = Field(
        default=2048,
        ge=512,
        description="Minimum prompt tokens before enabling Vertex AI context caching.",
    )
    context_cache_ttl_seconds: int = Field(
        default=1800,
        ge=60,
        le=86400,
        description="Time-to-live (seconds) for cached static constitution context.",
    )
    context_cache_intervals: int = Field(
        default=10,
        ge=1,
        description="Number of invocations before refreshing cached context.",
    )
    max_tool_response_chars: int = Field(
        default=28000,
        ge=2000,
        description="Maximum serialized characters returned directly to LLM from a tool.",
    )

    # Guardrails & PII redaction
    model_armor_enabled: bool = Field(
        default=False,
        description="Enable Google Cloud Model Armor prompt & response sanitization.",
    )
    model_armor_template_id: str = Field(
        default="maintenance-agent-guardrail",
        description="Model Armor template ID provisioned in google_cloud_location.",
    )
    dlp_enabled: bool = Field(
        default=False,
        description="Enable Google Cloud Sensitive Data Protection (DLP) API redaction.",
    )
    dlp_inspect_template_name: str = Field(
        default="",
        description="Full Cloud DLP InspectTemplate resource name.",
    )
    dlp_deidentify_template_name: str = Field(
        default="",
        description="Full Cloud DLP DeidentifyTemplate resource name.",
    )
    self_eval_min_score: float = Field(
        default=0.80,
        ge=0.0,
        le=1.0,
        description="Minimum self-evaluation quality score required to pass guardrail.",
    )

    # Secret Manager references (never raw secrets)
    ticketing_api_token_secret_id: str = Field(
        default="maintenance-agent-ticketing-token",
        description="Secret Manager secret ID for change-management ticketing bearer token.",
    )
    ticketing_webhook_url_secret_id: str = Field(
        default="maintenance-agent-ticketing-webhook",
        description="Secret Manager secret ID for change-management webhook endpoint.",
    )
    secret_cache_ttl_seconds: int = Field(
        default=300,
        ge=10,
        le=3600,
        description="In-memory TTL in seconds for Secret Manager secret lookups.",
    )

    # Observability
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO",
        description="Minimum structured log level.",
    )
    otel_service_name: str = Field(
        default="gcp-maintenance-agent-classifier",
        description="OpenTelemetry service.name resource attribute.",
    )
    otel_exporter: Literal["cloud_trace", "otlp", "console", "none"] = Field(
        default="console",
        description="OpenTelemetry span exporter target.",
    )
    otel_exporter_otlp_endpoint: str = Field(
        default="",
        description="OTLP HTTP endpoint when otel_exporter='otlp'.",
    )

    # Organization scanning & controls
    max_concurrent_projects: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum concurrent per-project GCP API requests during org scans.",
    )
    maintenance_lookahead_days: int = Field(
        default=90,
        ge=1,
        le=365,
        description="Default lookahead horizon in days for upcoming maintenance events.",
    )
    enable_maintenance_mutations: bool = Field(
        default=False,
        description=(
            "Explicit opt-in flag required to execute live maintenance reschedule/apply "
            "API mutations even after human-in-the-loop approval."
        ),
    )
    enable_endoflife_live_api: bool = Field(
        default=True,
        description="Query public endoflife.date API for live software-provider EOL dates.",
    )
    use_mock_gcp_data: bool = Field(
        default=False,
        description="Use deterministic synthetic org fixture data for offline demos/tests.",
    )

    @model_validator(mode="after")
    def _reject_embedded_secrets(self) -> AgentSettings:
        """Prevent accidental hardcoded API keys or private keys in config fields."""
        checked_fields = (
            "ticketing_api_token_secret_id",
            "ticketing_webhook_url_secret_id",
            "session_db_url_secret_id",
            "google_cloud_project",
            "model_armor_template_id",
        )
        for field_name in checked_fields:
            value = getattr(self, field_name, "")
            for pattern in _SECRET_LEAK_PATTERNS:
                if pattern.search(value):
                    raise ValueError(
                        f"Field '{field_name}' appears to contain a raw credential or API key. "
                        "Store credentials in Google Cloud Secret Manager and pass only the "
                        "secret ID."
                    )
        return self

    @property
    def model_armor_template_name(self) -> str:
        """Return the fully qualified regional Model Armor template resource name."""
        return (
            f"projects/{self.google_cloud_project}/locations/"
            f"{self.google_cloud_location}/templates/{self.model_armor_template_id}"
        )


@lru_cache(maxsize=1)
def get_settings() -> AgentSettings:
    """Return a cached singleton AgentSettings instance."""
    return AgentSettings()

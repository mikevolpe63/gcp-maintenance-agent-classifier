"""Active PII & credential redaction using Cloud DLP + deterministic local scrubbers.

Runs in two places:
1. Synchronously inside the structured JSON logging pipeline so PII/tokens never
   reach stdout or Cloud Logging.
2. Asynchronously (using Google Cloud Sensitive Data Protection / DLP when enabled)
   prior to persisting conversation transcripts or summaries into long-term Memory Bank.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings

# Ordered from most specific (credentials/keys) to general PII patterns.
_LOCAL_REDACTION_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "PRIVATE_KEY",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "GCP_API_KEY",
        re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
        "[REDACTED_GCP_API_KEY]",
    ),
    (
        "BEARER_OR_JWT_TOKEN",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*|\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
        "[REDACTED_AUTH_TOKEN]",
    ),
    (
        "GITHUB_OR_GENERIC_SECRET_TOKEN",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b|\bsk-[A-Za-z0-9]{20,}\b"),
        "[REDACTED_SECRET_TOKEN]",
    ),
    (
        "EMAIL_ADDRESS",
        re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "US_SSN",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED_SSN]",
    ),
    (
        "IPV4_ADDRESS",
        re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"),
        "[REDACTED_IP]",
    ),
    (
        "PHONE_NUMBER",
        re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)"),
        "[REDACTED_PHONE]",
    ),
)

_SENSITIVE_KEY_NAMES = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "api_key",
        "apikey",
        "access_token",
        "refresh_token",
        "authorization",
        "private_key",
        "client_secret",
        "token",
        "dsn",
    }
)

_DEFAULT_DLP_INFO_TYPES = (
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "IP_ADDRESS",
    "PERSON_NAME",
    "GCP_API_KEY",
    "GCP_CREDENTIALS",
    "AUTH_TOKEN",
    "CREDIT_CARD_NUMBER",
    "US_SOCIAL_SECURITY_NUMBER",
)


@dataclass
class PiiRedactionResult:
    """Result of scrubbing a string payload for PII and credentials."""

    redacted_text: str
    redaction_count: int = 0
    matched_categories: list[str] = field(default_factory=list)
    used_cloud_dlp: bool = False


class PiiRedactor:
    """Dual-layer PII redactor backed by Google Cloud DLP and local deterministic regexes."""

    def __init__(
        self,
        settings: AgentSettings | None = None,
        dlp_client: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any | None:
        if not self._settings.dlp_enabled:
            return None
        if self._dlp_client is None:
            try:
                from google.cloud import dlp_v2

                self._dlp_client = dlp_v2.DlpServiceClient()
            except Exception:
                return None
        return self._dlp_client

    def redact_text_local(self, text: str) -> PiiRedactionResult:
        """Synchronously scrub PII and secrets using deterministic local regex patterns."""
        if not text:
            return PiiRedactionResult(redacted_text=text)

        redacted = text
        total_replacements = 0
        matched: list[str] = []

        for category, pattern, replacement in _LOCAL_REDACTION_RULES:
            redacted, count = pattern.subn(replacement, redacted)
            if count > 0:
                total_replacements += count
                matched.append(category)

        return PiiRedactionResult(
            redacted_text=redacted,
            redaction_count=total_replacements,
            matched_categories=matched,
            used_cloud_dlp=False,
        )

    def redact_text_with_dlp(self, text: str) -> PiiRedactionResult:
        """Scrub text via Google Cloud Sensitive Data Protection (DLP) + local fallback."""
        if not text:
            return PiiRedactionResult(redacted_text=text)

        # Always apply local credential & PII patterns first as defense-in-depth.
        local_result = self.redact_text_local(text)
        candidate = local_result.redacted_text

        client = self._get_dlp_client()
        if client is None:
            return local_result

        parent = f"projects/{self._settings.google_cloud_project}/locations/global"
        request: dict[str, Any] = {
            "parent": parent,
            "item": {"value": candidate},
        }
        if self._settings.dlp_deidentify_template_name:
            request["deidentify_template_name"] = self._settings.dlp_deidentify_template_name
            if self._settings.dlp_inspect_template_name:
                request["inspect_template_name"] = self._settings.dlp_inspect_template_name
        else:
            request["inspect_config"] = {
                "info_types": [{"name": name} for name in _DEFAULT_DLP_INFO_TYPES]
            }
            request["deidentify_config"] = {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            }

        try:
            response = client.deidentify_content(request=request)
            dlp_text = response.item.value
            changed = dlp_text != candidate
            categories = list(local_result.matched_categories)
            if changed and "CLOUD_DLP_INFO_TYPE" not in categories:
                categories.append("CLOUD_DLP_INFO_TYPE")
            return PiiRedactionResult(
                redacted_text=dlp_text,
                redaction_count=local_result.redaction_count + (1 if changed else 0),
                matched_categories=categories,
                used_cloud_dlp=True,
            )
        except Exception:
            # Never fail open: local redaction already scrubbed high-risk patterns.
            return local_result

    async def redact_text_async(self, text: str) -> PiiRedactionResult:
        """Run Cloud DLP + local PII redaction off the asyncio event loop."""
        return await asyncio.to_thread(self.redact_text_with_dlp, text)

    def redact_structure(self, data: Any, *, use_dlp: bool = False) -> Any:
        """Recursively redact sensitive keys and string values in nested dicts/lists."""
        if isinstance(data, str):
            res = self.redact_text_with_dlp(data) if use_dlp else self.redact_text_local(data)
            return res.redacted_text
        if isinstance(data, dict):
            sanitized: dict[Any, Any] = {}
            for key, value in data.items():
                key_lower = str(key).lower()
                if key_lower in _SENSITIVE_KEY_NAMES or any(
                    token in key_lower for token in ("secret", "token", "password", "private_key")
                ):
                    # Preserve Secret Manager secret IDs while redacting actual secret values.
                    if key_lower.endswith("_secret_id"):
                        sanitized[key] = value
                    else:
                        sanitized[key] = "[REDACTED_CREDENTIAL]"
                else:
                    sanitized[key] = self.redact_structure(value, use_dlp=use_dlp)
            return sanitized
        if isinstance(data, list):
            return [self.redact_structure(item, use_dlp=use_dlp) for item in data]
        if isinstance(data, tuple):
            return tuple(self.redact_structure(item, use_dlp=use_dlp) for item in data)
        return data

    def contains_unredacted_pii(self, text: str) -> list[str]:
        """Return list of sensitive pattern categories detected in text (used by self-eval)."""
        return self.redact_text_local(text).matched_categories

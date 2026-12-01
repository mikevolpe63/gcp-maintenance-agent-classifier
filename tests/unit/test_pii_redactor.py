"""Unit tests for PII & credential redaction (local defense-in-depth + Cloud DLP client)."""

from __future__ import annotations

from types import SimpleNamespace

from gcp_maintenance_agent.config.settings import AgentSettings
from gcp_maintenance_agent.security.pii_redactor import PiiRedactor


def test_local_pii_redactor_scrubs_emails_ips_phones_and_credentials() -> None:
    """Verify all sensitive PII and credential classes are actively scrubbed."""
    redactor = PiiRedactor(settings=AgentSettings(dlp_enabled=False))
    sample = (
        "Contact operator alice.smith@example.com or 555-867-5309 from 10.24.18.99 "
        "with key AIza" + "B" * 35 + " and Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456"
    )
    result = redactor.redact_text_local(sample)

    assert "alice.smith@example.com" not in result.redacted_text
    assert "555-867-5309" not in result.redacted_text
    assert "10.24.18.99" not in result.redacted_text
    assert "AIza" not in result.redacted_text
    assert "eyJhbGci" not in result.redacted_text
    assert "[REDACTED_EMAIL]" in result.redacted_text
    assert "[REDACTED_GCP_API_KEY]" in result.redacted_text
    assert result.redaction_count >= 5


def test_redact_structure_preserves_secret_ids_but_scrubs_raw_tokens() -> None:
    """Secret Manager secret_id references remain readable while actual secrets are masked."""
    redactor = PiiRedactor(settings=AgentSettings(dlp_enabled=False))
    scrubbed = redactor.redact_structure(
        {
            "ticketing_api_token_secret_id": "maintenance-agent-ticketing-token",
            "api_token": "super-secret-value",
            "nested": {"owner_email": "ops@example.com"},
        }
    )

    assert scrubbed["ticketing_api_token_secret_id"] == "maintenance-agent-ticketing-token"
    assert scrubbed["api_token"] == "[REDACTED_CREDENTIAL]"
    assert scrubbed["nested"]["owner_email"] == "[REDACTED_EMAIL]"


def test_cloud_dlp_redaction_invokes_dlp_client_when_enabled() -> None:
    """When dlp_enabled=True, PiiRedactor delegates to Cloud DLP deidentify_content."""
    captured_requests: list[dict[str, object]] = []

    class _FakeDlpClient:
        def deidentify_content(self, *, request: dict[str, object]) -> object:
            captured_requests.append(request)
            return SimpleNamespace(
                item=SimpleNamespace(value="Operator [PERSON_NAME] reviewed maintenance.")
            )

    settings = AgentSettings(
        dlp_enabled=True,
        google_cloud_project="test-project",
        dlp_deidentify_template_name="projects/test-project/locations/global/deidentifyTemplates/tpl-1",
    )
    redactor = PiiRedactor(settings=settings, dlp_client=_FakeDlpClient())
    result = redactor.redact_text_with_dlp("Operator Jane Doe reviewed maintenance.")

    assert result.used_cloud_dlp is True
    assert "[PERSON_NAME]" in result.redacted_text
    assert len(captured_requests) == 1
    assert captured_requests[0]["deidentify_template_name"].endswith("/tpl-1")

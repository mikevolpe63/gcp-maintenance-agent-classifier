# Security Policy

## Security Architecture

This agent enforces defense-in-depth across every execution boundary:

1. **Zero Hardcoded Secrets**: GCP API authentication uses Workload Identity / Application Default Credentials. Third-party credentials (ticketing webhooks, bearer tokens, session DB DSNs) are resolved at runtime through Google Cloud Secret Manager (`src/gcp_maintenance_agent/security/secret_manager.py`). `AgentSettings` explicitly rejects raw API key patterns.
2. **Prompt & Response Guardrails**: `ModelArmorAndSelfEvalGuardrailPlugin` integrates with Google Cloud Model Armor (`modelarmor_v1.ModelArmorClient` via regional endpoints) plus deterministic prompt-injection screening to block jailbreaks, policy bypasses, and secret exfiltration.
3. **Active PII & Credential Redaction**: `PiiRedactor` scrubs emails, phone numbers, IP addresses, SSNs, JWT/Bearer tokens, GCP API keys, and PEM private keys synchronously in the `structlog` JSON logging pipeline and asynchronously via Google Cloud Sensitive Data Protection (Cloud DLP) before persisting to Memory Bank.
4. **Human-in-the-Loop (HITL) Confirmation**: All state-mutating tools (`reschedule_gcp_maintenance_window`, `trigger_on_demand_gcp_maintenance`, `create_maintenance_remediation_ticket`) require explicit ADK `ToolConfirmation` approval AND default to dry-run (`ENABLE_MAINTENANCE_MUTATIONS=false`) with read-only IAM bindings (`enable_maintenance_mutations = false` in Terraform).

## Reporting a Vulnerability

Please open a private security advisory through GitHub Security Advisories rather than filing a public issue containing exploit details.

# GCP Maintenance Impact Classifier & Dual Deprecation Auditor Agent

A production-ready multi-agent **Google Agent Development Kit (ADK)** system that recursively scans every active project in a Google Cloud Organization, classifies upcoming maintenance events by operational impact, generates actionable pre-maintenance playbooks, and categorizes & flags deprecations from **both Google Cloud Platform and upstream software providers**.

Built to meet enterprise **AgentOps** standards: multi-agent orchestration, strategic Gemini Flash/Pro model routing, context compaction & caching, persistent Vertex AI / SQL sessions, non-blocking async Memory Bank consolidation, Cloud Model Armor & inline self-evaluation guardrails, Human-in-the-Loop (HITL) approval gates, Cloud DLP PII redaction, OpenTelemetry tracing, structured Intent-vs-Outcome JSON logging, Terraform IaC, Secret Manager, and automated ADK evaluation suites.

---

## Core Capabilities

1. **Organization-Wide Project Discovery** (`discover_gcp_organization_projects`)
   - Recursively walks `organizations/{org_id}` and all nested folders via Cloud Resource Manager (`google-cloud-resource-manager`), classifying projects by environment tier (`production`, `staging`, `development`, `shared_infrastructure`) while reporting IAM-skipped folders transparently.
2. **Upcoming Maintenance Collection & Impact Classification**
   - Fans out concurrently across all discovered projects to query the **Google Cloud Unified Maintenance API** (`maintenance.googleapis.com`) and **Personalized Service Health API** (`servicehealth.googleapis.com`).
   - Scores every upcoming maintenance event (`0–100` blast radius) into explicit tiers (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `INFORMATIONAL`) with transparent scoring rationale.
3. **Actionable Pre-Maintenance Playbooks** (`generate_pre_maintenance_runbook`)
   - Builds service-specific preparation checklists (`T-14d` through post-window verification), copy-pasteable `gcloud` / `kubectl` verification and backup commands, rollback contingencies, and stakeholder communication notices.
4. **Dual-Source Deprecation Auditing (GCP + Software Providers)**
   - **GCP Platform Deprecations (`GCP_PLATFORM`)**: Queries Cloud Recommender (`google.cloud.deprecation.GeneralRecommender`) across all projects and regions, categorizing findings into `API_SUNSET`, `SERVICE_RETIREMENT`, `BREAKING_CHANGE`, `MACHINE_OR_HARDWARE_EOL`, and `OS_IMAGE_EOL`.
   - **Software Provider & Managed Runtime Deprecations (`SOFTWARE_PROVIDER` / `SHARED_MANAGED_RUNTIME`)**: Inventories deployed databases (PostgreSQL, MySQL, SQL Server, Redis), Kubernetes cluster versions, language runtimes (Python, Node.js, .NET, Go), OS images (Debian, Ubuntu, RHEL), and orchestration frameworks (Apache Airflow) via Cloud Asset Inventory (`cloudasset.googleapis.com`), cross-referencing upstream vendor End-of-Life schedules via the public [`endoflife.date`](https://endoflife.date) API and an embedded public lifecycle catalog.
   - **Compound Risk Detection**: Automatically flags resources exposed to *both* upcoming disruptive maintenance and an EOL/deprecated runtime or API.
5. **Human-in-the-Loop (HITL) Operational Controls**
   - High-stakes actions (`reschedule_gcp_maintenance_window`, `trigger_on_demand_gcp_maintenance`, `create_maintenance_remediation_ticket`) enforce ADK `FunctionTool(..., require_confirmation=True)` and explicit `tool_context.request_confirmation(...)` pauses before any change is applied.

---

## Multi-Agent Architecture

```mermaid
flowchart TD
    User["SRE / Platform Operator"] --> GuardIn["Model Armor & Security Guardrail (before_model)"]
    GuardIn --> Coord["maintenance_operations_coordinator (Gemini 2.5 Pro + PreloadMemoryTool)"]

    Coord --> Seq["org_maintenance_audit_pipeline (SequentialAgent)"]
    Coord -. "HITL Confirmation Gate" .-> Mut["HITL Remediation Tools (Reschedule / Apply / Ticket)"]

    Seq --> S1["1. org_discovery_agent (Gemini 2.5 Flash)"]
    S1 --> S2["2. parallel_collection_and_audit_stage (ParallelAgent)"]

    S2 --> P1["maintenance_collector_and_classifier_agent (Flash)"]
    S2 --> P2["gcp_deprecation_auditor_agent (Flash)"]
    S2 --> P3["software_deprecation_auditor_agent (Flash)"]

    P1 & P2 & P3 --> S3["3. remediation_and_synthesis_agent (Gemini 2.5 Pro + Vertex AI Search)"]
    S3 --> S4["4. self_evaluation_critic_agent (Flash temp=0.0, SelfEvaluationVerdict)"]

    S4 --> GuardOut["Model Armor + Self-Eval Guardrail (after_model)"]
    GuardOut --> AsyncMem["AsyncMemoryManager (Background Task + Cloud DLP Redaction -> Memory Bank)"]
    GuardOut --> User
```

See [docs/architecture.md](docs/architecture.md) for detailed telemetry, compaction, and security flow diagrams.

---

## Quick Start

### 1. Local Installation

```bash
git clone https://github.com/your-org/gcp-maintenance-agent-classifier.git
cd gcp-maintenance-agent-classifier

python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,eval,postgres]"

cp .env.example .env
```

### 2. Offline Synthetic Demo (Zero GCP Credentials Needed)

Run a complete deterministic multi-project scan against the included synthetic organization snapshot:

```bash
USE_MOCK_GCP_DATA=true ENABLE_ENDOFLIFE_LIVE_API=false gcp-maintenance-agent scan --org-id 123456789012
```

### 3. Interactive ADK Web UI

Authenticate with Application Default Credentials (`gcloud auth application-default login`) and launch the ADK Web UI:

```bash
adk web src --port 8000
```

### 4. Using Google Agents CLI (`google-agents-cli`) & ADK CLI

This repository is structured for seamless workflows with **Google Agents CLI (`google-agents-cli`)** and the **ADK CLI (`adk`)**:

```bash
# Install or bootstrap Agents CLI tooling
uvx google-agents-cli setup

# Run the golden multi-turn evaluation suite via Agents CLI or ADK CLI
agents-cli eval run --dataset tests/eval/evalsets/maintenance_classifier.evalset.json
# or directly with ADK:
adk eval src/gcp_maintenance_agent \
  tests/eval/evalsets/maintenance_classifier.evalset.json \
  --config_file_path=tests/eval/eval_config.json

# Deploy to Cloud Run or Vertex AI Agent Engine
agents-cli deploy --project my-agentops-host-project --region us-central1
```

See [docs/deployment.md](docs/deployment.md) for full **Terraform IaC**, **Agents CLI**, and **Secret Manager** deployment instructions.

---

## Running Tests & Quality Checks

```bash
# Unit tests + offline golden regression suite
make test

# Linting, formatting, strict typing, and Bandit SAST
make lint
make typecheck
make security-scan

# Validate Terraform IaC
make tf-validate
```

---

## Required Least-Privilege IAM Roles

All IAM bindings are provisioned automatically by [`terraform/iam.tf`](terraform/iam.tf):

| Scope | IAM Role | Purpose |
| --- | --- | --- |
| Organization | `roles/resourcemanager.organizationViewer` | Inspect target GCP organization |
| Organization | `roles/resourcemanager.folderViewer` | Recursively traverse nested folders |
| Organization | `roles/browser` | List active projects across the hierarchy |
| Organization | `roles/maintenance.viewer` | Query Unified Maintenance API (`maintenance.googleapis.com`) |
| Organization | `roles/servicehealth.viewer` | Query Personalized Service Health (`servicehealth.googleapis.com`) |
| Organization | `roles/recommender.viewer` | Query `google.cloud.deprecation.GeneralRecommender` |
| Organization | `roles/cloudasset.viewer` | Inventory databases, GKE clusters, runtimes, and VMs |
| Organization *(opt-in)* | `roles/maintenance.admin` | Only granted if `enable_maintenance_mutations = true` |
| Host Project | `roles/aiplatform.user` | Invoke Vertex AI Gemini models, Agent Engine Sessions & Memory Bank |
| Host Project | `roles/modelarmor.user` | Sanitize prompts & responses via Model Armor |
| Host Project | `roles/dlp.user` | De-identify PII via Sensitive Data Protection (Cloud DLP) |
| Host Project | `roles/secretmanager.secretAccessor` | Retrieve runtime webhook/DB credentials from Secret Manager |
| Host Project | `roles/logging.logWriter`, `roles/cloudtrace.agent`, `roles/monitoring.metricWriter` | Cloud Logging JSON logs, OpenTelemetry Cloud Trace, and alerting metrics |

---

## AgentOps Code Review Matrix Traceability

See [docs/agentops_rubric_mapping.md](docs/agentops_rubric_mapping.md) for a complete criterion-by-criterion mapping covering all 19 AgentOps engineering standards across Tool Design, Context & Memory, Orchestration & Guardrails, Observability & PII Redaction, and IaC/CI/CD.

---

## License

Licensed under the [Apache License 2.0](LICENSE).

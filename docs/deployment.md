# Deployment & Infrastructure as Code Guide

This guide covers provisioning all required Google Cloud resources via **Terraform** and operating the agent lifecycle using **Google Agents CLI (`google-agents-cli`)** and **ADK CLI (`adk`)**.

---

## 1. Provision Infrastructure with Terraform

The `terraform/` directory provisions:
- Required Google Cloud APIs (`terraform/apis.tf`)
- Dedicated least-privilege Workload Identity Service Account & org/project IAM bindings (`terraform/iam.tf`)
- Google Cloud Secret Manager secret containers (`terraform/security.tf`)
- Regional Google Cloud Model Armor template (`google_model_armor_template`)
- Cloud Sensitive Data Protection (DLP) inspect & de-identify templates (`google_data_loss_prevention_*_template`)
- Artifact Registry Docker repository, Cloud Run v2 service, and optional Vertex AI Reasoning Engine (`terraform/runtime.tf`)
- Cloud Logging log-based metrics and Cloud Monitoring guardrail alerting policy (`terraform/observability.tf`)

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your host project_id, organization_id, and container_image_uri

terraform init
terraform validate
terraform plan -out=tfplan
terraform apply tfplan
```

### Populate Secret Manager Versions Out-of-Band

Never store raw tokens or database credentials in `.tfvars` or Git. Populate secret versions directly after `terraform apply`:

```bash
# Example: ticketing webhook endpoint and bearer token
printf '%s' "https://ticketing.example.com/api/v1/changes" | \
  gcloud secrets versions add maintenance-agent-ticketing-webhook \
    --project=my-agentops-host-project --data-file=-

printf '%s' "YOUR_RUNTIME_BEARER_TOKEN" | \
  gcloud secrets versions add maintenance-agent-ticketing-token \
    --project=my-agentops-host-project --data-file=-

# Example: Cloud SQL PostgreSQL DSN (when using DatabaseSessionService)
printf '%s' "postgresql+asyncpg://agent_user:PASSWORD@/adk_sessions?host=/cloudsql/PROJECT:REGION:INSTANCE" | \
  gcloud secrets versions add maintenance-agent-session-db-url \
    --project=my-agentops-host-project --data-file=-
```

---

## 2. Build & Push Container Image

```bash
REGION=us-central1
PROJECT_ID=my-agentops-host-project
IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/gcp-maintenance-agent/classifier:1.0.0"

gcloud auth configure-docker "${REGION}-docker.pkg.dev"
docker build -t "${IMAGE}" .
docker push "${IMAGE}"
```

---

## 3. Lifecycle Workflows with Google Agents CLI & ADK CLI

### Google Agents CLI (`google-agents-cli`)

Google's open-source **Agents CLI** (`google/agents-cli`, formerly Agent Starter Pack) streamlines evaluation, prompt optimization, and deployment on Google Cloud:

```bash
# 1. Initialize Agents CLI tooling (requires uv or pip)
uvx google-agents-cli setup

# 2. Run the golden regression evaluation dataset locally
agents-cli eval run \
  --dataset tests/eval/evalsets/maintenance_classifier.evalset.json

# 3. Synthesize additional multi-turn edge-case scenarios
agents-cli eval dataset synthesize --count 10

# 4. Compare regression metrics before/after prompt or tool updates
agents-cli eval compare eval_results/baseline.json eval_results/candidate.json

# 5. Deploy agent directly to Google Cloud Run or Vertex AI Agent Engine
agents-cli deploy \
  --project my-agentops-host-project \
  --region us-central1
```

### Native ADK CLI (`adk`)

```bash
# Launch interactive local UI with trace & session inspector
adk web src --port 8000

# Run ADK golden evaluation suite
adk eval src/gcp_maintenance_agent \
  tests/eval/evalsets/maintenance_classifier.evalset.json \
  --config_file_path=tests/eval/eval_config.json

# Deploy to Cloud Run using ADK CLI
adk deploy cloud_run \
  --project=my-agentops-host-project \
  --region=us-central1 \
  --service_name=gcp-maintenance-agent \
  src/gcp_maintenance_agent

# Deploy to Vertex AI Agent Engine (Managed Sessions + Memory Bank)
adk deploy agent_engine \
  --project=my-agentops-host-project \
  --region=us-central1 \
  --display_name="GCP Maintenance Classifier Agent" \
  src/gcp_maintenance_agent
```

---

## 4. Enabling Live Maintenance Mutations (Optional)

By default, the agent runs in **read-only advisory mode** (`enable_maintenance_mutations = false` in Terraform and `ENABLE_MAINTENANCE_MUTATIONS=false` at runtime). Even after a human approves a HITL confirmation prompt, mutating tools record an approved dry-run recommendation.

To enable live maintenance rescheduling or on-demand application after human sign-off:
1. Set `enable_maintenance_mutations = true` in `terraform.tfvars` and run `terraform apply` (grants `roles/maintenance.admin`).
2. Confirm Model Armor (`MODEL_ARMOR_ENABLED=true`) and Cloud DLP (`DLP_ENABLED=true`) are active in the Cloud Run service environment.

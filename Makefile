.PHONY: install dev-install lint typecheck security-scan test eval adk-web agents-cli-setup agents-cli-eval agents-cli-deploy tf-init tf-validate tf-plan

PYTHON ?= python3
ORG_ID ?= 123456789012
PROJECT_ID ?= my-agentops-host-project
REGION ?= us-central1

install:
	$(PYTHON) -m pip install -e .

dev-install:
	$(PYTHON) -m pip install -e ".[dev,eval,postgres]"

lint:
	ruff check src tests
	ruff format --check src tests

typecheck:
	mypy src

security-scan:
	bandit -r src -c pyproject.toml

test:
	pytest tests/unit -v --cov=gcp_maintenance_agent --cov-report=term-missing

eval:
	adk eval src/gcp_maintenance_agent tests/eval/evalsets/maintenance_classifier.evalset.json \
		--config_file_path=tests/eval/eval_config.json

adk-web:
	adk web src --port 8000

# Agents CLI (google-agents-cli) workflows
agents-cli-setup:
	uvx google-agents-cli setup

agents-cli-eval:
	agents-cli eval run --dataset tests/eval/evalsets/maintenance_classifier.evalset.json

agents-cli-deploy:
	agents-cli deploy --project $(PROJECT_ID) --region $(REGION)

# Standalone CLI quick scan (mock mode for local demo)
demo-scan:
	USE_MOCK_GCP_DATA=true gcp-maintenance-agent scan --org-id $(ORG_ID)

# Terraform IaC workflows
tf-init:
	terraform -chdir=terraform init

tf-validate:
	terraform -chdir=terraform fmt -check -recursive
	terraform -chdir=terraform validate

tf-plan:
	terraform -chdir=terraform plan -var="project_id=$(PROJECT_ID)" -var="organization_id=$(ORG_ID)"

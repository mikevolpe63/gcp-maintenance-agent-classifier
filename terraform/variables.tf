variable "project_id" {
  description = "Host Google Cloud project ID for Vertex AI, Cloud Run, DLP, Model Armor, and Secret Manager."
  type        = string
}

variable "organization_id" {
  description = "Numeric Google Cloud Organization ID to audit across all folders and projects."
  type        = string

  validation {
    condition     = can(regex("^\\d{6,20}$", var.organization_id))
    error_message = "organization_id must be a numeric Google Cloud Organization ID (6-20 digits)."
  }
}

variable "region" {
  description = "Primary Google Cloud region for Vertex AI, Model Armor, Artifact Registry, and Cloud Run."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Deployment environment label (staging or production)."
  type        = string
  default     = "production"

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be either 'staging' or 'production'."
  }
}

variable "service_account_id" {
  description = "Account ID for the dedicated least-privilege runtime service account."
  type        = string
  default     = "gcp-maintenance-agent-sa"
}

variable "container_image_uri" {
  description = "Fully qualified Artifact Registry container image URI deployed to Cloud Run or Agent Engine."
  type        = string
}

variable "enable_maintenance_mutations" {
  description = "When true, grants roles/maintenance.admin for HITL-confirmed reschedule/apply operations. Defaults to read-only."
  type        = bool
  default     = false
}

variable "deploy_vertex_agent_engine" {
  description = "When true, provisions a Vertex AI Reasoning Engine (Agent Engine) BYOC deployment."
  type        = bool
  default     = false
}

variable "vertex_ai_search_data_store_id" {
  description = "Optional Vertex AI Search data store resource path for organizational SRE runbook grounding."
  type        = string
  default     = ""
}

variable "agent_engine_id" {
  description = "Existing or managed Vertex AI Agent Engine ID for VertexAiSessionService and Memory Bank."
  type        = string
  default     = ""
}

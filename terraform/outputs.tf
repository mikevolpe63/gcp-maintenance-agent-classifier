output "service_account_email" {
  description = "Least-privilege runtime service account email."
  value       = google_service_account.agent_runtime.email
}

output "cloud_run_service_uri" {
  description = "Internal Cloud Run service URL hosting the ADK API server."
  value       = google_cloud_run_v2_service.agent_service.uri
}

output "model_armor_template_name" {
  description = "Regional Model Armor template resource name."
  value       = google_model_armor_template.agent_guardrail.name
}

output "dlp_inspect_template_name" {
  description = "Cloud DLP inspect template resource name."
  value       = google_data_loss_prevention_inspect_template.agent_pii_inspect.name
}

output "dlp_deidentify_template_name" {
  description = "Cloud DLP de-identify template resource name."
  value       = google_data_loss_prevention_deidentify_template.agent_pii_deidentify.name
}

output "artifact_registry_repository" {
  description = "Artifact Registry Docker repository path."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_images.repository_id}"
}

output "vertex_ai_reasoning_engine_name" {
  description = "Vertex AI Agent Engine resource name (if enabled)."
  value       = var.deploy_vertex_agent_engine ? google_vertex_ai_reasoning_engine.agent_engine[0].name : ""
}

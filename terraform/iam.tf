resource "google_service_account" "agent_runtime" {
  project      = var.project_id
  account_id   = var.service_account_id
  display_name = "GCP Maintenance & Deprecation Classifier Agent Runtime"
  description  = "Least-privilege Workload Identity service account for org-wide maintenance and deprecation auditing."
}

locals {
  # Organization-level read-only roles enabling recursive discovery and auditing across all projects.
  org_readonly_roles = toset([
    "roles/resourcemanager.organizationViewer",
    "roles/resourcemanager.folderViewer",
    "roles/browser",
    "roles/maintenance.viewer",
    "roles/servicehealth.viewer",
    "roles/recommender.viewer",
    "roles/cloudasset.viewer",
  ])

  # Host-project roles for Vertex AI, Model Armor, Cloud DLP, Secret Manager, and Observability.
  host_project_roles = toset([
    "roles/aiplatform.user",
    "roles/dlp.user",
    "roles/modelarmor.user",
    "roles/secretmanager.secretAccessor",
    "roles/logging.logWriter",
    "roles/cloudtrace.agent",
    "roles/monitoring.metricWriter",
  ])
}

resource "google_organization_iam_member" "agent_org_readonly" {
  for_each = local.org_readonly_roles

  org_id = var.organization_id
  role   = each.value
  member = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# Opt-in maintenance admin binding ONLY when explicit HITL live mutations are enabled.
resource "google_organization_iam_member" "agent_org_maintenance_admin" {
  count = var.enable_maintenance_mutations ? 1 : 0

  org_id = var.organization_id
  role   = "roles/maintenance.admin"
  member = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_project_iam_member" "agent_host_project_roles" {
  for_each = local.host_project_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_project_iam_member" "agent_vertex_search_viewer" {
  count = var.vertex_ai_search_data_store_id != "" ? 1 : 0

  project = var.project_id
  role    = "roles/discoveryengine.viewer"
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}

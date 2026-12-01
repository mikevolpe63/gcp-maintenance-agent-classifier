resource "google_artifact_registry_repository" "agent_images" {
  project       = var.project_id
  location      = var.region
  repository_id = "gcp-maintenance-agent"
  description   = "Container images for GCP Maintenance & Deprecation Classifier Agent."
  format        = "DOCKER"

  depends_on = [google_project_service.enabled_apis]
}

resource "google_cloud_run_v2_service" "agent_service" {
  project  = var.project_id
  name     = "gcp-maintenance-agent-${var.environment}"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"

  template {
    service_account = google_service_account.agent_runtime.email

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    containers {
      image = var.container_image_uri

      resources {
        limits = {
          cpu    = "2"
          memory = "2Gi"
        }
      }

      env {
        name  = "ENVIRONMENT"
        value = var.environment
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "true"
      }
      env {
        name  = "GCP_ORGANIZATION_ID"
        value = var.organization_id
      }
      env {
        name  = "SESSION_BACKEND"
        value = var.agent_engine_id != "" ? "vertex_ai" : "database"
      }
      env {
        name  = "MEMORY_BACKEND"
        value = var.agent_engine_id != "" ? "vertex_ai_memory_bank" : "in_memory"
      }
      env {
        name  = "AGENT_ENGINE_ID"
        value = var.agent_engine_id
      }
      env {
        name  = "MODEL_ARMOR_ENABLED"
        value = "true"
      }
      env {
        name  = "MODEL_ARMOR_TEMPLATE_ID"
        value = google_model_armor_template.agent_guardrail.template_id
      }
      env {
        name  = "DLP_ENABLED"
        value = "true"
      }
      env {
        name  = "DLP_INSPECT_TEMPLATE_NAME"
        value = google_data_loss_prevention_inspect_template.agent_pii_inspect.name
      }
      env {
        name  = "DLP_DEIDENTIFY_TEMPLATE_NAME"
        value = google_data_loss_prevention_deidentify_template.agent_pii_deidentify.name
      }
      env {
        name  = "OTEL_EXPORTER"
        value = "cloud_trace"
      }
      env {
        name  = "ENABLE_MAINTENANCE_MUTATIONS"
        value = tostring(var.enable_maintenance_mutations)
      }
      env {
        name  = "VERTEX_AI_SEARCH_DATA_STORE_ID"
        value = var.vertex_ai_search_data_store_id
      }
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_project_iam_member.agent_host_project_roles,
  ]
}

# Optional Vertex AI Agent Engine (Reasoning Engine BYOC) deployment
resource "google_vertex_ai_reasoning_engine" "agent_engine" {
  count = var.deploy_vertex_agent_engine ? 1 : 0

  project      = var.project_id
  region       = var.region
  display_name = "gcp-maintenance-classifier-${var.environment}"
  description  = "Multi-agent GCP maintenance impact classifier and dual deprecation auditor."

  spec {
    container_spec {
      image_uri = var.container_image_uri
      port      = 8080
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_project_iam_member.agent_host_project_roles,
  ]
}

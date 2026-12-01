# =============================================================================
# Secret Manager Containers (secret versions are populated out-of-band so raw
# credentials never appear in Terraform state or Git repositories)
# =============================================================================

locals {
  managed_secrets = toset([
    "maintenance-agent-ticketing-token",
    "maintenance-agent-ticketing-webhook",
    "maintenance-agent-session-db-url",
  ])
}

resource "google_secret_manager_secret" "agent_secrets" {
  for_each = local.managed_secrets

  project   = var.project_id
  secret_id = each.value

  labels = {
    app         = "gcp-maintenance-agent-classifier"
    environment = var.environment
  }

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

# =============================================================================
# Google Cloud Model Armor Guardrail Template (Prompt Injection & Malicious URI)
# =============================================================================

resource "google_model_armor_template" "agent_guardrail" {
  project     = var.project_id
  location    = var.region
  template_id = "maintenance-agent-guardrail"

  filter_config {
    pi_and_jailbreak_filter_settings {
      filter_enforcement = "ENABLED"
      confidence_level   = "MEDIUM_AND_ABOVE"
    }

    malicious_uri_filter_settings {
      filter_enforcement = "ENABLED"
    }
  }

  depends_on = [google_project_service.enabled_apis]
}

# =============================================================================
# Google Cloud Sensitive Data Protection (Cloud DLP) Templates for PII Redaction
# =============================================================================

resource "google_data_loss_prevention_inspect_template" "agent_pii_inspect" {
  parent       = "projects/${var.project_id}/locations/global"
  display_name = "Maintenance Agent PII & Credential Inspection Template"
  description  = "Detects PII and cloud credentials prior to long-term memory persistence."

  inspect_config {
    info_types {
      name = "EMAIL_ADDRESS"
    }
    info_types {
      name = "PHONE_NUMBER"
    }
    info_types {
      name = "IP_ADDRESS"
    }
    info_types {
      name = "PERSON_NAME"
    }
    info_types {
      name = "GCP_API_KEY"
    }
    info_types {
      name = "GCP_CREDENTIALS"
    }
    info_types {
      name = "AUTH_TOKEN"
    }
    info_types {
      name = "US_SOCIAL_SECURITY_NUMBER"
    }
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_data_loss_prevention_deidentify_template" "agent_pii_deidentify" {
  parent       = "projects/${var.project_id}/locations/global"
  display_name = "Maintenance Agent PII De-Identification Template"
  description  = "Redacts sensitive infoTypes with canonical placeholders before Memory Bank writes."

  deidentify_config {
    info_type_transformations {
      transformations {
        info_types {
          name = "EMAIL_ADDRESS"
        }
        primitive_transformation {
          replace_config {
            new_value {
              string_value = "[REDACTED_EMAIL]"
            }
          }
        }
      }

      transformations {
        info_types {
          name = "PHONE_NUMBER"
        }
        primitive_transformation {
          replace_config {
            new_value {
              string_value = "[REDACTED_PHONE]"
            }
          }
        }
      }

      transformations {
        info_types {
          name = "IP_ADDRESS"
        }
        primitive_transformation {
          replace_config {
            new_value {
              string_value = "[REDACTED_IP]"
            }
          }
        }
      }

      transformations {
        info_types {
          name = "GCP_API_KEY"
        }
        info_types {
          name = "GCP_CREDENTIALS"
        }
        info_types {
          name = "AUTH_TOKEN"
        }
        primitive_transformation {
          replace_config {
            new_value {
              string_value = "[REDACTED_CREDENTIAL]"
            }
          }
        }
      }
    }
  }

  depends_on = [google_project_service.enabled_apis]
}

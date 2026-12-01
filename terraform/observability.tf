resource "google_logging_metric" "tool_outcome_failures" {
  project     = var.project_id
  name        = "maintenance_agent_tool_outcome_failures"
  description = "Counts tool executions where actual outcome diverged from agent intent."
  filter      = <<-EOT
    jsonPayload.service="gcp-maintenance-agent-classifier"
    AND jsonPayload.event_type="agent_action_outcome"
    AND jsonPayload.intent_matched_outcome=false
  EOT

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_logging_metric" "guardrail_blocks" {
  project     = var.project_id
  name        = "maintenance_agent_guardrail_blocks"
  description = "Counts prompts or responses intercepted by Model Armor or local security guardrails."
  filter      = <<-EOT
    jsonPayload.service="gcp-maintenance-agent-classifier"
    AND (jsonPayload.event="guardrail_prompt_blocked" OR jsonPayload.event="model_armor_prompt_blocked" OR jsonPayload.event="model_armor_response_blocked")
  EOT

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_monitoring_alert_policy" "guardrail_spike_alert" {
  project      = var.project_id
  display_name = "Maintenance Agent Guardrail Block Spike"
  combiner     = "OR"

  conditions {
    display_name = "Guardrail blocks > 5 in 15 minutes"

    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.guardrail_blocks.name}\" AND resource.type=\"cloud_run_revision\""
      comparison      = "COMPARISON_GT"
      threshold_value = 5
      duration        = "60s"

      aggregations {
        alignment_period   = "900s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }

  depends_on = [google_logging_metric.guardrail_blocks]
}

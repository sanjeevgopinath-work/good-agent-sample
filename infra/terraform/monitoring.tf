# ==============================================================================
# Cloud Monitoring Log-Based Metrics & SLO Alert Policies
# ==============================================================================

resource "google_logging_metric" "tool_errors" {
  name        = "ngo_supply_agent_tool_errors_${var.environment}"
  description = "Counts tool failures and unhandled exceptions emitted by ObservabilityAndGuardrailPlugin."
  filter      = <<-EOT
    jsonPayload.logger="ngo_supply_agent.observability"
    AND (
      jsonPayload.context.status="error"
      OR jsonPayload.message:"Unhandled tool exception"
    )
  EOT

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_logging_metric" "circuit_breaker_trips" {
  name        = "ngo_supply_agent_circuit_breaker_${var.environment}"
  description = "Counts invocations where the per-invocation tool call budget circuit breaker tripped."
  filter      = <<-EOT
    jsonPayload.logger="ngo_supply_agent.observability"
    AND jsonPayload.message="Tool call circuit breaker tripped"
  EOT

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_monitoring_alert_policy" "high_tool_error_rate" {
  display_name = "NGO Supply Agent (${var.environment}) — Elevated Tool Error Rate"
  combiner     = "OR"
  enabled      = true

  conditions {
    display_name = "More than 10 tool errors in 5 minutes"
    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.tool_errors.name}\""
      comparison      = "COMPARISON_GT"
      threshold_value = 10
      duration        = "300s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }

  notification_channels = var.alert_notification_channels

  documentation {
    content   = "Inspect Cloud Trace spans under service `ngo_supply_agent` and verify BigQuery / Google Maps Platform quotas."
    mime_type = "text/markdown"
  }
}

resource "google_monitoring_alert_policy" "circuit_breaker_alert" {
  display_name = "NGO Supply Agent (${var.environment}) — Tool Loop Circuit Breaker Triggered"
  combiner     = "OR"
  enabled      = true

  conditions {
    display_name = "Circuit breaker tripped >= 3 times in 10 minutes"
    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.circuit_breaker_trips.name}\""
      comparison      = "COMPARISON_GT"
      threshold_value = 2
      duration        = "600s"
      aggregations {
        alignment_period   = "600s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }

  notification_channels = var.alert_notification_channels

  documentation {
    content   = "Repeated tool-call budget exhaustion indicates an LLM prompt loop or persistent backend error. Inspect Cloud Trace."
    mime_type = "text/markdown"
  }
}

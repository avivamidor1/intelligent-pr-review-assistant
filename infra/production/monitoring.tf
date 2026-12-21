# The alert policies (Phase 1 M10; imported in M13 by their IDs, so the runbook's IDs stay
# valid). deploy/monitoring/alert-*.json stay the reviewed source and keep their own tests
# (D24): they're read with jsondecode and mapped onto the provider's blocks below.
#
# The mapping carries exactly the fields those files use; tests/avivops/test_infra_policy.py
# fails if a file uses a key that isn't mapped here (it would otherwise never reach GCP).
# The notification channel stays manual (04 P-10) and is attached by ID only.

locals {
  monitoring_dir = "${path.module}/../../deploy/monitoring"

  # Keyed by file name: alert-error-logged.json -> "error-logged".
  alert_policies = {
    for f in fileset(local.monitoring_dir, "alert-*.json") :
    trimsuffix(trimprefix(f, "alert-"), ".json") => jsondecode(file("${local.monitoring_dir}/${f}"))
  }
}

resource "google_monitoring_alert_policy" "avivops" {
  for_each = local.alert_policies

  project               = var.project_id
  display_name          = each.value.displayName
  combiner              = each.value.combiner
  enabled               = each.value.enabled
  severity              = each.value.severity
  notification_channels = [var.notification_channel]

  documentation {
    content   = each.value.documentation.content
    mime_type = each.value.documentation.mimeType
  }

  dynamic "conditions" {
    for_each = each.value.conditions
    content {
      display_name = conditions.value.displayName

      dynamic "condition_threshold" {
        for_each = try([conditions.value.conditionThreshold], [])
        content {
          filter                  = condition_threshold.value.filter
          comparison              = condition_threshold.value.comparison
          threshold_value         = try(condition_threshold.value.thresholdValue, 0) # omitted = 0, as the API returns it
          duration                = condition_threshold.value.duration
          evaluation_missing_data = condition_threshold.value.evaluationMissingData

          dynamic "aggregations" {
            for_each = condition_threshold.value.aggregations
            content {
              alignment_period     = aggregations.value.alignmentPeriod
              per_series_aligner   = aggregations.value.perSeriesAligner
              cross_series_reducer = aggregations.value.crossSeriesReducer
            }
          }

          trigger {
            count = condition_threshold.value.trigger.count
          }
        }
      }

      dynamic "condition_matched_log" {
        for_each = try([conditions.value.conditionMatchedLog], [])
        content {
          filter = condition_matched_log.value.filter
        }
      }
    }
  }

  alert_strategy {
    auto_close = each.value.alertStrategy.autoClose

    dynamic "notification_rate_limit" {
      for_each = try([each.value.alertStrategy.notificationRateLimit], [])
      content {
        period = notification_rate_limit.value.period
      }
    }
  }

  depends_on = [google_project_service.production["monitoring.googleapis.com"]]
}

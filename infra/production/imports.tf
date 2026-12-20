# One-time imports of the existing resources (D17; IDs from 05-m11-plan.md "Import IDs").
# Removed after the successful apply (07-m13-plan.md decision 1): kept, they'd fail a rebuild
# plan ("cannot import non-existent remote object").

import {
  for_each = local.production_apis
  to       = google_project_service.production[each.key]
  id       = "aviv-517610/${each.key}"
}

import {
  to = google_artifact_registry_repository.avivops
  id = "projects/aviv-517610/locations/us-central1/repositories/avivops"
}

import {
  to = google_compute_global_address.avivops
  id = "projects/aviv-517610/global/addresses/avivops-ip"
}

import {
  to = google_dns_record_set.api
  id = "projects/aviv-517610/managedZones/avivops-com/rrsets/api.avivops.com./A"
}

import {
  for_each = local.secrets
  to       = google_secret_manager_secret.avivops[each.key]
  id       = "projects/aviv-517610/secrets/${each.key}"
}

import {
  for_each = local.secrets
  to       = google_secret_manager_secret_iam_member.workload[each.key]
  id       = "projects/aviv-517610/secrets/${each.key} roles/secretmanager.secretAccessor ${local.workload_principal}"
}

# By ID (05 P11-P13), keyed like monitoring.tf: the file name without "alert-" and ".json".
import {
  for_each = {
    "error-logged"       = "3685052804821006049"
    "container-restarts" = "13864507005300211662"
    "left-running"       = "3685052804821004748"
  }
  to = google_monitoring_alert_policy.avivops[each.key]
  id = "projects/aviv-517610/alertPolicies/${each.value}"
}

# The cluster (M13.3): no resource block yet on purpose. You draft it with
# `terraform plan -generate-config-out=generated_cluster.tf`; it is then trimmed into cluster.tf.
import {
  to = google_container_cluster.avivops
  id = "projects/aviv-517610/locations/us-central1/clusters/avivops"
}

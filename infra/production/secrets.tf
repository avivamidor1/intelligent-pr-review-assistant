# The service's three secrets (Phase 1 M6.7; imported in M13). Terraform owns the secret
# objects and who can read them, never their values (D18): there is no secret version resource
# or data source here, so no value enters state, plans or logs. You add values with
# `gcloud secrets versions add NAME --data-file=-` (04 N-6).

locals {
  secrets = toset([
    "anthropic-api-key",
    "github-app-private-key",
    "github-webhook-secret",
  ])

  # The pod's Kubernetes service account avivops/avivops, through GKE Workload Identity.
  workload_principal = "principal://iam.googleapis.com/projects/${var.project_number}/locations/global/workloadIdentityPools/${var.project_id}.svc.id.goog/subject/ns/avivops/sa/avivops"
}

resource "google_secret_manager_secret" "avivops" {
  for_each = local.secrets

  project   = var.project_id
  secret_id = each.key

  # Non-authoritative: only the labels listed here are managed.
  labels = {
    app = "avivops"
  }

  replication {
    auto {}
  }

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.production["secretmanager.googleapis.com"]]
}

# The pod reads each secret (versions/latest) through the Secret Manager CSI add-on.
resource "google_secret_manager_secret_iam_member" "workload" {
  for_each = local.secrets

  project   = var.project_id
  secret_id = google_secret_manager_secret.avivops[each.key].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = local.workload_principal
}

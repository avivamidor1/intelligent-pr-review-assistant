# The image repository (Phase 1 M6; imported in M13). Its cleanup policies replace
# deploy/artifact-registry-cleanup.json (D24), with the values exactly as the API returned them
# (07-m13-plan.md decision 7); since M17 (R5) 15 versions are kept instead of 10. The
# repository-level IAM grants (github-deployer writer, github-terraform admin) are in
# infra/bootstrap (06-m12-plan.md decision 3).
resource "google_artifact_registry_repository" "avivops" {
  project       = var.project_id
  location      = var.region
  repository_id = "avivops"
  format        = "DOCKER"
  mode          = "STANDARD_REPOSITORY"
  description   = "AvivOps service images"

  # Keep wins over delete: the 15 newest versions stay whatever their age.
  cleanup_policy_dry_run = false

  cleanup_policies {
    id     = "delete-older-than-30d"
    action = "DELETE"
    condition {
      tag_state  = "ANY"
      older_than = "2592000s" # 30 days
    }
  }

  cleanup_policies {
    id     = "keep-most-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 15
    }
  }

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.production["artifactregistry.googleapis.com"]]
}

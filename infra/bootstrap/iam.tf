# CI identities and every grant to them (D15: only you apply these). Non-authoritative
# _iam_member resources only: nothing here replaces a policy or a role's member list.
# No service-account keys: CI authenticates through WIF.
#
# github-deployer (existing, imported unchanged): image push, the workload deploy, e2e.yml.

resource "google_service_account" "github_deployer" {
  project      = var.project_id
  account_id   = "github-deployer"
  display_name = "GitHub Actions deploy (AvivOps)"

  lifecycle {
    prevent_destroy = true
  }
}

# Any token admitted by pool "github" for this repository; the provider's condition narrows it
# to main, environment production, deploy.yml and e2e.yml.
resource "google_service_account_iam_member" "github_deployer_wif" {
  service_account_id = google_service_account.github_deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/projects/${var.project_number}/locations/global/workloadIdentityPools/${google_iam_workload_identity_pool.github.workload_identity_pool_id}/attribute.repository_id/${var.github_repository_id}"
}

resource "google_project_iam_member" "github_deployer_container_developer" {
  project = var.project_id
  role    = "roles/container.developer"
  member  = "serviceAccount:${google_service_account.github_deployer.email}"
}

# On the repository, not the project (06-m12-plan.md decision 3). The repository itself is
# managed by infra/production (M13); in a rebuild, re-apply bootstrap after production.
resource "google_artifact_registry_repository_iam_member" "github_deployer_writer" {
  project    = var.project_id
  location   = var.region
  repository = "avivops"
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.github_deployer.email}"
}

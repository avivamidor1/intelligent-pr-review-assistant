# CI identities and every grant to them (D15: only you apply these). Non-authoritative
# _iam_member resources only: nothing here replaces a policy or a role's member list.
# No service-account keys: CI authenticates through WIF.
#
# github-deployer (existing, imported unchanged): image push, the workload deploy, e2e.yml.
# github-terraform and github-planner (new, M12.2): below.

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

# github-terraform (new): applies infra/production from infra.yml on main (D19; 06 decision 7).
# Admin roles per managed service; no project-IAM admin role (D15); no access to secret values.

resource "google_service_account" "github_terraform" {
  project      = var.project_id
  account_id   = "github-terraform"
  display_name = "GitHub Actions Terraform apply (AvivOps)"

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.bootstrap["iam.googleapis.com"]]
}

# Only tokens admitted by pool "github-terraform" (its provider: main, production, infra.yml).
resource "google_service_account_iam_member" "github_terraform_wif" {
  service_account_id = google_service_account.github_terraform.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/projects/${var.project_number}/locations/global/workloadIdentityPools/${google_iam_workload_identity_pool.github_terraform.workload_identity_pool_id}/attribute.repository_id/${var.github_repository_id}"
}

resource "google_project_iam_member" "github_terraform" {
  for_each = toset([
    "roles/compute.publicIpAdmin",          # the static IP
    "roles/compute.viewer",                 # read-only: the cluster's node pools, while there are any (M17.3)
    "roles/container.clusterAdmin",         # the cluster; no Kubernetes objects
    "roles/dns.admin",                      # the A record (the zone is only read)
    "roles/monitoring.alertPolicyEditor",   # the alert policies; not the channel
    "roles/serviceusage.serviceUsageAdmin", # the production APIs
  ])

  project = var.project_id
  role    = each.key
  member  = "serviceAccount:${google_service_account.github_terraform.email}"
}

# Separate from the for_each above: the custom role's name is only known after it exists.
resource "google_project_iam_member" "github_terraform_secret_objects" {
  project = var.project_id
  role    = google_project_iam_custom_role.secret_object_admin.name
  member  = "serviceAccount:${google_service_account.github_terraform.email}"
}

# On the avivops repository only (cleanup policies); can't create repositories (rebuild: 04 §6).
resource "google_artifact_registry_repository_iam_member" "github_terraform_admin" {
  project    = var.project_id
  location   = var.region
  repository = "avivops"
  role       = "roles/artifactregistry.admin"
  member     = "serviceAccount:${google_service_account.github_terraform.email}"
}

resource "google_storage_bucket_iam_member" "github_terraform_state" {
  bucket = google_storage_bucket.tfstate.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.github_terraform.email}"
}

# github-planner (new): plans infra/production from infra.yml on PRs and the weekly drift run.
# Read-only predefined roles for exactly what production manages; no basic role (roles/viewer
# would expose the notification channel); no secretmanager.versions.access.

resource "google_service_account" "github_planner" {
  project      = var.project_id
  account_id   = "github-planner"
  display_name = "GitHub Actions Terraform plan (AvivOps)"

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.bootstrap["iam.googleapis.com"]]
}

# Only tokens admitted by pool "github-planner" (its provider: this repository, infra.yml).
resource "google_service_account_iam_member" "github_planner_wif" {
  service_account_id = google_service_account.github_planner.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/projects/${var.project_number}/locations/global/workloadIdentityPools/${google_iam_workload_identity_pool.github_planner.workload_identity_pool_id}/attribute.repository_id/${var.github_repository_id}"
}

resource "google_project_iam_member" "github_planner" {
  for_each = toset([
    "roles/artifactregistry.reader",         # the repository
    "roles/compute.viewer",                  # the static IP and the cluster's node pools
    "roles/container.clusterViewer",         # the cluster's metadata only
    "roles/dns.reader",                      # the zone and the A record
    "roles/monitoring.alertPolicyViewer",    # the alert policies; not the channel
    "roles/secretmanager.viewer",            # secret metadata and IAM; no values
    "roles/serviceusage.serviceUsageViewer", # the production APIs
  ])

  project = var.project_id
  role    = each.key
  member  = "serviceAccount:${google_service_account.github_planner.email}"
}

# Plans run with -lock=false: reading state is enough.
resource "google_storage_bucket_iam_member" "github_planner_state" {
  bucket = google_storage_bucket.tfstate.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.github_planner.email}"
}

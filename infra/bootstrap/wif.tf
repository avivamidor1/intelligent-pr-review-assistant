# Workload Identity Federation for GitHub Actions (06-m12-plan.md decision 1): one provider per
# pool, because a principalSet is pool-wide. Three pools:
# - "github" / "github-actions" (existing): deploy.yml and e2e.yml as github-deployer. Imported
#   (imports.tf) and must match the live resources exactly (05-m11-plan.md "Workload Identity
#   Federation"): the mapping and the condition are copied character for character.
# - "github-terraform" (new): infra.yml applying, as github-terraform.
# - "github-planner" (new): infra.yml planning, as github-planner.

resource "google_iam_workload_identity_pool" "github" {
  project                   = var.project_id
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.bootstrap["iam.googleapis.com"]]
}

resource "google_iam_workload_identity_pool_provider" "github_actions" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"
  display_name                       = "AvivOps GitHub deploy"

  attribute_mapping = {
    "google.subject"          = "assertion.sub"
    "attribute.repository_id" = "assertion.repository_id"
    "attribute.ref"           = "assertion.ref"
    "attribute.environment"   = "assertion.environment"
    "attribute.workflow_ref"  = "assertion.workflow_ref"
  }

  attribute_condition = "assertion.repository_id == '1451926991' && assertion.ref == 'refs/heads/main' && assertion.environment == 'production' && (assertion.workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/deploy.yml@') || assertion.workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/e2e.yml@'))"

  # No allowed_audiences: the live provider accepts the default audience.
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  lifecycle {
    prevent_destroy = true
  }
}

# github-terraform (new): infra.yml applying infra/production, called from deploy.yml on main in
# environment production. Its own pool, so nothing this provider admits can reach another SA.
resource "google_iam_workload_identity_pool" "github_terraform" {
  project                   = var.project_id
  workload_identity_pool_id = "github-terraform"
  display_name              = "GitHub Actions: Terraform apply"

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.bootstrap["iam.googleapis.com"]]
}

resource "google_iam_workload_identity_pool_provider" "github_terraform" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github_terraform.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-terraform"
  display_name                       = "GitHub Actions: Terraform apply"

  # job_workflow_ref is the called reusable workflow (infra.yml), not the caller.
  attribute_mapping = {
    "google.subject"             = "assertion.sub"
    "attribute.repository_id"    = "assertion.repository_id"
    "attribute.ref"              = "assertion.ref"
    "attribute.environment"      = "assertion.environment"
    "attribute.job_workflow_ref" = "assertion.job_workflow_ref"
  }

  attribute_condition = "assertion.repository_id == '1451926991' && assertion.ref == 'refs/heads/main' && assertion.environment == 'production' && assertion.job_workflow_ref == 'avivamidor1/intelligent-pr-review-assistant/.github/workflows/infra.yml@refs/heads/main'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  lifecycle {
    prevent_destroy = true
  }
}

# github-planner (new): infra.yml planning infra/production, on any ref (PR branches, the weekly
# drift run). Read-only roles only.
resource "google_iam_workload_identity_pool" "github_planner" {
  project                   = var.project_id
  workload_identity_pool_id = "github-planner"
  display_name              = "GitHub Actions: Terraform plan"

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.bootstrap["iam.googleapis.com"]]
}

resource "google_iam_workload_identity_pool_provider" "github_planner" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github_planner.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-planner"
  display_name                       = "GitHub Actions: Terraform plan"

  attribute_mapping = {
    "google.subject"             = "assertion.sub"
    "attribute.repository_id"    = "assertion.repository_id"
    "attribute.job_workflow_ref" = "assertion.job_workflow_ref"
  }

  attribute_condition = "assertion.repository_id == '1451926991' && assertion.job_workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/infra.yml@')"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  lifecycle {
    prevent_destroy = true
  }
}

# In CI (.github/workflows/infra.yml): github-planner plans on PRs and weekly, github-terraform
# applies on merge. Locally: your Application Default Credentials (infra/README.md).
provider "google" {
  project = var.project_id
  region  = var.region
}

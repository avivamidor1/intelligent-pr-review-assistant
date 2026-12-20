# Planned and applied locally by you with Application Default Credentials until M14 wires CI
# (04 N-3; 07-m13-plan.md decision 2). Then: github-planner plans on PRs, github-terraform
# applies on merge.
provider "google" {
  project = var.project_id
  region  = var.region
}

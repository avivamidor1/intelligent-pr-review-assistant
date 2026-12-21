# The APIs the resources in this root use (06-m12-plan.md decision 4). All seven were already
# enabled and were imported in M13.5. The APIs CI authentication needs are in infra/bootstrap.
#
# disable_on_destroy = false: removing a block from code never disables an API.
locals {
  production_apis = toset([
    "artifactregistry.googleapis.com",
    "compute.googleapis.com",
    "container.googleapis.com",
    "dns.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "secretmanager.googleapis.com",
  ])
}

resource "google_project_service" "production" {
  for_each = local.production_apis

  project            = var.project_id
  service            = each.key
  disable_on_destroy = false
}

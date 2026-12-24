# The GKE Autopilot cluster (Phase 1 M6; imported in M13). Drafted with
# `terraform plan -generate-config-out` and trimmed to what we mean to manage
# (07-m13-plan.md decision 3). Everything else Autopilot manages itself (node pools, add-ons,
# autoscaling, logging and monitoring components, IP ranges, datapath) and stays out of the
# code: the provider reads those as computed values.
resource "google_container_cluster" "avivops" {
  project  = var.project_id
  name     = "avivops"
  location = var.region

  enable_autopilot = true
  network          = "projects/${var.project_id}/global/networks/default"
  subnetwork       = "projects/${var.project_id}/regions/${var.region}/subnetworks/default"

  release_channel {
    channel = "REGULAR"
  }

  # Upgrades happen at night (M17, R7): 01:00-05:00 UTC every day. A daily window lasts 4 hours.
  maintenance_policy {
    daily_maintenance_window {
      start_time = "01:00"
    }
  }

  # The Secret Manager CSI add-on that mounts the service's secrets.
  secret_manager_config {
    enabled = true
  }

  # Terraform-only: a destroy or replace fails while this is true in state (the importer sets it).
  deletion_protection = true

  # Recreating the cluster would also need a new certificate (60-90 min) and a new deploy.
  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.production["container.googleapis.com"]]
}

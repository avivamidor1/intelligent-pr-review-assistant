# Terraform state for both roots (D16; 06-m12-plan.md decision 5): prefix "bootstrap" here,
# "production" in M13. The name is literal because a backend block can't use variables.
#
# Versioning keeps every state write (no lifecycle rule: a year of small states is a few MB).
# Soft delete is left at the server default (7 days). Project Owners and Editors keep Google's
# default convenience bindings on this bucket: an accepted risk (decision 5, 5a withdrawn).
resource "google_storage_bucket" "tfstate" {
  name          = "aviv-517610-tfstate"
  project       = var.project_id
  location      = "US-CENTRAL1"
  storage_class = "STANDARD"

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.bootstrap["storage.googleapis.com"]]
}

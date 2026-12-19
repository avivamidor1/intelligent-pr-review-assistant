# Bootstrap is applied only by you, from your laptop, with Application Default Credentials
# (06-m12-plan.md decision 8; 04 N-2). CI never applies this root and never plans it (D20).
provider "google" {
  project = var.project_id
  region  = var.region
}

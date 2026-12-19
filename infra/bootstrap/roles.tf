# The one custom role (06-m12-plan.md decision 7): github-terraform manages secret objects and
# who can read them, but holds no secretmanager.versions.* permission, so CI can't read or add
# secret values (D18, principle 5). Values are added by you with gcloud (04 N-6).
#
# Custom roles are soft-deleted for 7 days and their ID can stay blocked for up to 37: hence
# prevent_destroy.
resource "google_project_iam_custom_role" "secret_object_admin" {
  project     = var.project_id
  role_id     = "avivopsSecretObjectAdmin"
  title       = "AvivOps secret objects admin"
  description = "Manage Secret Manager secrets and their IAM, without access to secret values (versions)."
  stage       = "GA"

  permissions = [
    "secretmanager.secrets.create",
    "secretmanager.secrets.delete",
    "secretmanager.secrets.get",
    "secretmanager.secrets.getIamPolicy",
    "secretmanager.secrets.list",
    "secretmanager.secrets.setIamPolicy",
    "secretmanager.secrets.update",
  ]

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.bootstrap["iam.googleapis.com"]]
}

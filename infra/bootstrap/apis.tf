# APIs that CI authentication and the bootstrap itself depend on (06-m12-plan.md decision 4).
# All five were already enabled and were imported in M12.4. cloudresourcemanager was enabled by
# you with gcloud before the first plan (decision 2), because refreshing project IAM needs it;
# in a rebuild, enable it the same way before the first plan. The other seven APIs belong to
# infra/production (M13).
#
# disable_on_destroy = false: removing a block from code never disables an API.
resource "google_project_service" "bootstrap" {
  for_each = toset([
    "cloudresourcemanager.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "storage.googleapis.com",
    "sts.googleapis.com",
  ])

  project            = var.project_id
  service            = each.key
  disable_on_destroy = false
}

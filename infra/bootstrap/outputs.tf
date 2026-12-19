# Non-sensitive identifiers the workflows use (M14).

output "state_bucket" {
  description = "The Terraform state bucket (both roots)."
  value       = google_storage_bucket.tfstate.name
}

output "deployer_workload_identity_provider" {
  description = "WIF provider for deploy.yml and e2e.yml."
  value       = google_iam_workload_identity_pool_provider.github_actions.name
}

output "deployer_service_account" {
  description = "Service account for the image push, the workload deploy and the E2E."
  value       = google_service_account.github_deployer.email
}

output "terraform_workload_identity_provider" {
  description = "WIF provider for infra.yml applying infra/production."
  value       = google_iam_workload_identity_pool_provider.github_terraform.name
}

output "terraform_service_account" {
  description = "Service account that applies infra/production."
  value       = google_service_account.github_terraform.email
}

output "planner_workload_identity_provider" {
  description = "WIF provider for infra.yml planning infra/production."
  value       = google_iam_workload_identity_pool_provider.github_planner.name
}

output "planner_service_account" {
  description = "Read-only service account that plans infra/production."
  value       = google_service_account.github_planner.email
}

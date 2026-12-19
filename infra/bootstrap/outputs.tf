# Non-sensitive identifiers the workflows use (M14). The new identities' outputs come in M12.2.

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

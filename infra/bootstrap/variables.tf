# Values are in terraform.tfvars: identifiers only, nothing secret or personal.

variable "project_id" {
  description = "GCP project ID."
  type        = string
}

variable "project_number" {
  description = "GCP project number (used in WIF principal identifiers)."
  type        = string
}

variable "region" {
  description = "Region of the regional resources (Artifact Registry, the state bucket)."
  type        = string
}

variable "github_repository_id" {
  description = "Numeric ID of the GitHub repository allowed to federate (never reused, unlike a name)."
  type        = string
}

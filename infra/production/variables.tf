# Values are in terraform.tfvars: identifiers only, nothing secret or personal.

variable "project_id" {
  description = "GCP project ID."
  type        = string
}

variable "project_number" {
  description = "GCP project number (used in the workload's IAM principal)."
  type        = string
}

variable "region" {
  description = "Region of the regional resources (Artifact Registry, the cluster)."
  type        = string
}

variable "notification_channel" {
  description = "Resource name (ID) of the alert policies' notification channel. The channel itself stays manual (04 P-10)."
  type        = string

  validation {
    condition     = can(regex("^projects/[a-z0-9-]+/notificationChannels/[0-9]+$", var.notification_channel))
    error_message = "Must be a channel ID: projects/<project>/notificationChannels/<number>."
  }
}

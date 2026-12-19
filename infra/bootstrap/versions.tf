# Pinned exactly (docs/avivops/phase-2/06-m12-plan.md decision 6): the laptop and CI write the
# same state, so versions move together, by PR. The lock file pins the provider's hashes.
terraform {
  required_version = "1.17.3"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "8.12.0"
    }
  }
}

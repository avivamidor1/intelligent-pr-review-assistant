# One-time imports of what already exists (D17; 05-m11-plan.md "Import IDs", B1-B6; 06-m12-plan.md
# decision 4). The first plan must show these as "to import" with no change. Removed after the
# successful import (06 decision 10): kept, they would fail a rebuild plan.

# B1-B2: the pool and provider used by deploy.yml and e2e.yml.
import {
  to = google_iam_workload_identity_pool.github
  id = "projects/aviv-517610/locations/global/workloadIdentityPools/github"
}

import {
  to = google_iam_workload_identity_pool_provider.github_actions
  id = "projects/aviv-517610/locations/global/workloadIdentityPools/github/providers/github-actions"
}

# B3-B6: github-deployer and its three bindings.
import {
  to = google_service_account.github_deployer
  id = "projects/aviv-517610/serviceAccounts/github-deployer@aviv-517610.iam.gserviceaccount.com"
}

import {
  to = google_service_account_iam_member.github_deployer_wif
  id = "projects/aviv-517610/serviceAccounts/github-deployer@aviv-517610.iam.gserviceaccount.com roles/iam.workloadIdentityUser principalSet://iam.googleapis.com/projects/936912439652/locations/global/workloadIdentityPools/github/attribute.repository_id/1451926991"
}

import {
  to = google_project_iam_member.github_deployer_container_developer
  id = "aviv-517610 roles/container.developer serviceAccount:github-deployer@aviv-517610.iam.gserviceaccount.com"
}

import {
  to = google_artifact_registry_repository_iam_member.github_deployer_writer
  id = "projects/aviv-517610/locations/us-central1/repositories/avivops roles/artifactregistry.writer serviceAccount:github-deployer@aviv-517610.iam.gserviceaccount.com"
}

# The five bootstrap APIs (all enabled; cloudresourcemanager by you before the first plan).
import {
  to = google_project_service.bootstrap["cloudresourcemanager.googleapis.com"]
  id = "aviv-517610/cloudresourcemanager.googleapis.com"
}

import {
  to = google_project_service.bootstrap["iam.googleapis.com"]
  id = "aviv-517610/iam.googleapis.com"
}

import {
  to = google_project_service.bootstrap["iamcredentials.googleapis.com"]
  id = "aviv-517610/iamcredentials.googleapis.com"
}

import {
  to = google_project_service.bootstrap["storage.googleapis.com"]
  id = "aviv-517610/storage.googleapis.com"
}

import {
  to = google_project_service.bootstrap["sts.googleapis.com"]
  id = "aviv-517610/sts.googleapis.com"
}

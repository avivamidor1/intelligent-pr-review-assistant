# One-time imports of the existing resources (D17; IDs from 05-m11-plan.md "Import IDs").
# Removed after the successful apply (07-m13-plan.md decision 1): kept, they'd fail a rebuild
# plan ("cannot import non-existent remote object").

import {
  for_each = local.production_apis
  to       = google_project_service.production[each.key]
  id       = "aviv-517610/${each.key}"
}

import {
  to = google_artifact_registry_repository.avivops
  id = "projects/aviv-517610/locations/us-central1/repositories/avivops"
}

import {
  to = google_compute_global_address.avivops
  id = "projects/aviv-517610/global/addresses/avivops-ip"
}

import {
  to = google_dns_record_set.api
  id = "projects/aviv-517610/managedZones/avivops-com/rrsets/api.avivops.com./A"
}

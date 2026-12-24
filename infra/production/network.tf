# The edge's GCP side: the static IP the Ingress uses (by name, kubernetes.io/ingress.global-
# static-ip-name) and the api A record. The zone stays manual (04 P-5: created with the domain
# registration, DNSSEC on), so it's only read here.

resource "google_compute_global_address" "avivops" {
  project      = var.project_id
  name         = "avivops-ip"
  address_type = "EXTERNAL"
  ip_version   = "IPV4"
  description  = "AvivOps public address"

  # The address itself is allocated by Google and only read. Losing it would mean a new address,
  # a DNS change and a new FORWARDED_ALLOW_IPS value.
  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.production["compute.googleapis.com"]]
}

data "google_dns_managed_zone" "avivops" {
  project = var.project_id
  name    = "avivops-com"
}

resource "google_dns_record_set" "api" {
  project      = var.project_id
  managed_zone = data.google_dns_managed_zone.avivops.name
  name         = "api.${data.google_dns_managed_zone.avivops.dns_name}"
  type         = "A"
  ttl          = 300
  rrdatas      = [google_compute_global_address.avivops.address]

  lifecycle {
    prevent_destroy = true
  }
}

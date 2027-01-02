# 04 — Manual prerequisites: what stays outside the automation

> AvivOps Phase 2 · written 2026-12-17 (Step A), final in M17. The requirement asks to automate as much as possible and to **document what must be pre-configured by hand**. This is that list. Everything not listed here is code in this repository, applied by a pipeline.
>
> The Phase 1 secret-handling rules still apply ([phase-1 checklist](../phase-1/04-external-setup-checklist.md), header): no secret value in the chat, a commit, a YAML/HCL file, a variables file or a command line.

## 1. Why anything stays manual

An item stays manual for one of four reasons:
- **(A) It must exist before automation can run** (the chicken-and-egg layer).
- **(B) It's a purchase, a contract or an identity outside GCP** (domain, billing, GitHub, Anthropic).
- **(C) It's a secret value**, which must never enter Terraform state or public logs (D18).
- **(D) Automating it would need a privilege no CI identity should have, or would publish personal data** (the repository is public).

## 2. One-time prerequisites (already done in Phase 1, kept)

| # | Item | Reason | Status | Notes |
|---|---|---|---|---|
| P-1 | GCP project `aviv-517610`, Owner access for you | A | ✅ Phase 1 | Terraform references the project; it never creates or deletes it |
| P-2 | Billing account linked to the project | B | ✅ Phase 1 | |
| P-3 | Budget ₪70/month with email alerts | D (billing-account rights) | ✅ M6.3 / M10.3 | Not in Terraform (P6) |
| P-4 | Domain `avivops.com` registered (Cloud Domains) | B | ✅ before M7 | Renewal is a payment. **Automatic renewal is on**; the registration expires 2027-12-13 (checked 2026-12-18, M11) |
| P-5 | Cloud DNS zone `avivops-com` | B (created by the registration, tied to its name servers) | ✅ before M7 | Terraform **reads** it (data source) and manages only the `api` A record |
| P-6 | CAA: none, or allowing `pki.goog` | B | ✅ M7 | Only matters if CAA records are ever added |
| P-7 | GitHub App (permissions, events, webhook URL `https://api.avivops.com/webhooks/github`), its private key and webhook secret | B | ✅ M3 / M7.5 | No Terraform provider manages GitHub App registration |
| P-8 | Secret **values** in Secret Manager: `github-webhook-secret`, `github-app-private-key`, `anthropic-api-key` | C | ✅ M6.7 | Terraform owns the secret objects and their IAM; values are added with `gcloud secrets versions add NAME --data-file=-` |
| P-9 | Anthropic production key; spend limit in the Anthropic Console | B | Key ✅; **spend limit not set** (skipped in M10.3) | Still recommended |
| P-10 | Email notification channel `AvivOps email` | D (the address would be public) | ✅ M10.3 | Terraform attaches it to the alert policies by **ID** (not personal data) |
| P-11 | Repository settings: ruleset `main`, environment `production` (branch `main`), environment secret `E2E_GITHUB_TOKEN` | B, C | ✅ M8.8 / M9.3 | Token expires **2027-03-15** (runbook). Terraform's GitHub provider could manage the ruleset and environment, but that's GitHub, not the backend: out of scope |
| P-12 | Test repository `avivops-sandbox` with the App installed | B | ✅ M3 | |

## 3. New manual steps in Phase 2

| # | Item | Reason | When | What you do |
|---|---|---|---|---|
| N-1 | Install Terraform and Helm locally, at the pinned versions | — | M11.1 | `brew install …`; latest stable releases, pinned in M11. Since M15 the offline test suite needs Helm at exactly the pinned version |
| N-2 | **Apply `infra/bootstrap`** with your own credentials | A, D | ✅ M12.4 (2026-12-19/20), then whenever bootstrap changes | Done once ([06](06-m12-plan.md#m124-the-live-bootstrap-you-guided-2026-12-1920)): `gcloud services enable cloudresourcemanager.googleapis.com` (needed before the first plan: refreshing project IAM uses it, with ADC's quota project `aviv-517610`) → `gcloud auth application-default login` → `terraform init` (local state) → `plan` → `apply` → `backend.tf` → `terraform init -migrate-state` into `gs://aviv-517610-tfstate/bootstrap/`. **Later changes:** CI doesn't plan bootstrap (D20); you plan locally before the merge and record it in the PR, then apply after the merge ([`infra/README.md`](../../../infra/README.md)). **Accepted:** project Owners/Editors (incl. the Compute Engine default SA) can reach the state bucket through Google's default convenience bindings ([06](06-m12-plan.md) decision 5) |
| N-3 | Apply the first `infra/production` imports locally | A (CI apply doesn't exist yet) | ✅ M13.5 (2026-12-21) | Done ([07](07-m13-plan.md#m135-the-import-you-guided-2026-12-21)): `terraform init` (created the empty `production` state) → `plan -generate-config-out` (the cluster draft) → `plan -out` → reviewed together → `apply`: 20 imported, 0 changed → `plan` = no changes. **Since M14**, CI plans production changes on PRs and applies them on merge ([`infra/README.md`](../../../infra/README.md)) |
| N-4 | Add `infra / plan` (and `chart`, if separate) to the ruleset's required checks | B | ✅ `infra / plan` in M14.6 (2026-12-22). No `chart` check: the chart tests are part of `lint-test` (M15) | Repo → Settings → Rules → Rulesets → `main` |
| N-5 | Helm adoption of the live objects and the first `helm upgrade --install` | A (CI's Helm path doesn't exist yet) | ✅ M16.7 (2026-12-24) | Done once: the seven steps of the [M16 plan](10-m16-plan.md), decision 2, from your laptop, right before the M16 merge. A rebuilt cluster doesn't need it |
| N-6 | Create any **new** secret and add its first value | A, C | **before** the PR that adds it | `gcloud secrets create`, then `gcloud secrets versions add NAME --data-file=-`; the PR imports it. *Corrected in M17:* not after the merge, because the PR's `infra / plan` expects the secret to exist and the pod needs its value. Steps: [runbook](../phase-1/runbook.md#adding-a-secret) |

## 4. Recurring manual items

| When | Item | Phase 2 change |
|---|---|---|
| From about 2027-01-13 (15 days before expiry), before 2027-01-28, and then in the last 15 days of every 45-day certificate | Certificate renewal needs the LB up for a while, or accept the expiry ([runbook](../phase-1/runbook.md#certificate-renewal)) | Done by PR: `live: true`, then `live: false` (no CLI) |
| Before 2027-03-15 | Renew the E2E token (checklist G8) | Unchanged |
| On rotation | New secret value → new version → restart (`kubectl rollout restart` or a deploy) | Unchanged |
| Rarely | Bootstrap changes (a new CI identity, a role change) | Applied by you (N-2) |
| On provider/tool releases | Update Terraform/provider/Helm versions | A normal PR (Dependabot covers Actions only) |

## 5. What is now automated (was manual in Phase 1)

| Was | Now |
|---|---|
| APIs enabled with `gcloud services enable` | `google_project_service` |
| Artifact Registry repo and its cleanup policy | Terraform |
| GKE Autopilot cluster + Secret Manager add-on | Terraform (with deletion protection) |
| Secret objects and per-secret IAM for the pod | Terraform |
| Static IP and the A record | Terraform |
| WIF pool/provider, `github-deployer` and its roles | Terraform bootstrap (code; applied by you) |
| Alert policies (`gcloud monitoring policies create`) | Terraform from the same JSON files |
| Deploying the workload (`deploy.sh`) | Helm from CI |
| Pause/resume (`workload.sh` by hand) | A PR changing `live` |
| Rebuilding the cluster (documented commands) | `terraform apply` + a deploy |

## 6. Rebuild from nothing (for reference)

If the project had to be rebuilt, the order would be: P-1, P-2, P-3 → N-1 → enable `cloudresourcemanager` by hand → N-2 (bootstrap; its two repository-level grants on `avivops` fail until the repository exists) → `infra/production` apply (**locally by you**: CI's `github-terraform` can't create a cluster or a repository, [06](06-m12-plan.md) decision 7; creates a new cluster, IP, DNS record, secrets) → **re-apply bootstrap** (the repository-level grants) → P-8 (secret values) → P-10 (channel; put its ID in `terraform.tfvars`, apply) → the first deploy, with `live: false` in Git (`--create-namespace`) → a PR with `live: true` (new certificate: ~60–90 min) → update the GitHub App's webhook only if the hostname changed (P-7). A new static IP means a new address in the chart's `forwardedAllowIps`: Google allocates the address, so it can't be known in advance and must be updated by hand in `values-production.yaml` (the cross-layer test only checks the IP's name).

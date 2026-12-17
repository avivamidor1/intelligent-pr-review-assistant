# 01 — Assessment: Phase 1 as the starting point for Phase 2

> AvivOps Phase 2 · Step A · written 2026-12-17
> Read-only assessment. Based on the repository at `75b5b51` (Phase 1 complete) and the Phase 1 records. **The live GCP state was not queried** for this document; M11.3 confirms the inventory below with read-only `gcloud`/`kubectl` commands before any Terraform is written.

The architecture that closes the gap is in [02-architecture.md](02-architecture.md).

---

## 1. What Phase 1 delivered that Phase 2 builds on

| Area | As built in Phase 1 | Relevance to Phase 2 |
|---|---|---|
| Build | `deploy.yml`: `docker build --platform linux/amd64` → `deploy/smoke-test.sh` → push `us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:<sha12>` | **Kept as is** (requirement note) |
| CI on PRs | `ci.yml`: `lint-test` (ruff, pytest) and `image` (build + smoke test); both required by the `main` ruleset | Extended with Terraform and Helm checks |
| Google access from CI | Workload Identity Federation: pool `github`, provider `github-actions` (condition: repository ID `1451926991`, `refs/heads/main`, `deploy.yml` or `e2e.yml`, environment `production`), SA `github-deployer` (AR writer on `avivops`, `container.developer`). No keys | Pattern reused for two new identities (Terraform apply, plan) |
| In-cluster objects | Plain YAML in `deploy/k8s/` (00–60), tested offline by `tests/avivops/test_k8s_manifests.py` | Become the Helm chart's templates; the tests move to rendered output |
| Deploy | `deploy/deploy.sh <image>`: reads replicas and Ingress from the cluster, applies all but the Deployment/Ingress, applies the Deployment with the new image, re-applies the Ingress only if it existed, waits, scales back to 0 if it was paused, checks HTTPS if live | **Replaced** by `helm upgrade` |
| Pause/resume | `deploy/workload.sh status|resume|pause`: imperative `kubectl` (delete/apply the Ingress, scale) | Moves to Helm values; the script stays for E2E's temporary resume |
| E2E | `e2e.yml` after every successful deploy: state → resume if paused → `tests/e2e/run_e2e.py` → `restore` (always) | Kept; reads the state from Git instead of the cluster |
| Alerts | `deploy/monitoring/alert-*.json`, created once with `gcloud monitoring policies create` | Managed by Terraform from the same files |
| Docs | Runbook, k8s README, checklist with every manual action recorded | The inventory below comes from them |

**Why it fits well:** Phase 1 already keeps every non-secret value in Git (no repository variables), never stores a Google key, pins every action and base image, runs one deploy at a time, and tests its manifests and workflows offline. Phase 2 changes *how* the declared state is applied, not the security model.

## 2. Inventory: what exists and who created it

Every row was created by hand in Phase 1 (checklist items in brackets). "Phase 2 owner" is the proposal from [02-architecture.md](02-architecture.md).

### 2.1 Google Cloud (project `aviv-517610`, number `936912439652`, region `us-central1`)

| Resource | Created in | Phase 2 owner | Terraform resource (proposed) |
|---|---|---|---|
| Project, billing link | before Phase 1 | **manual** (04) | — (referenced by ID) |
| Budget ₪70/month with email alerts | M6.3 (C2) | **manual** (P6) | — |
| APIs: `container`, `artifactregistry`, `secretmanager`, `compute`, `iam`, `iamcredentials`, `sts`, `dns`, `monitoring`, `logging` | M6.3 (C3) | Terraform (bootstrap: the ones CI auth needs; production: the rest) | `google_project_service` (`disable_on_destroy = false`) |
| Artifact Registry repo `avivops` | M6.5 (C4) | Terraform production | `google_artifact_registry_repository` |
| AR cleanup policy (keep 10, delete > 30 days) | M8.4 (`deploy/artifact-registry-cleanup.json`, applied once) | Terraform production (`cleanup_policies` blocks); the JSON file is removed | same resource |
| Autopilot cluster `avivops`, regional, Regular channel, Secret Manager add-on | M6.6 (C5, C7) | Terraform production, **imported** | `google_container_cluster` (`enable_autopilot`, `secret_manager_config`, `deletion_protection`) |
| Secrets `github-webhook-secret`, `github-app-private-key`, `anthropic-api-key` (the secret objects) | M6.7 (C6) | Terraform production, imported | `google_secret_manager_secret` |
| Secret **values** (versions) | M6.7 | **manual, by design** (D18) | — never in Terraform |
| `roles/secretmanager.secretAccessor` per secret for the KSA principal `…/subject/ns/avivops/sa/avivops` | M6.7 (C7) | Terraform production | `google_secret_manager_secret_iam_member` |
| Global static IP `avivops-ip` (`34.117.122.90`) | M7.1 (C8) | Terraform production, imported | `google_compute_global_address` |
| Domain `avivops.com` (Cloud Domains registration) | before M7 (D1) | **manual** (a purchase) | — |
| Cloud DNS zone `avivops-com` (created with the registration) | before M7 (D2) | **manual**, read by Terraform | `data "google_dns_managed_zone"` |
| A record `api.avivops.com → 34.117.122.90`, TTL 300 | M7.2 (D4) | Terraform production, imported | `google_dns_record_set` |
| WIF pool `github`, provider `github-actions` | M8.4, widened M9.3 (C9) | Terraform bootstrap, imported | `google_iam_workload_identity_pool`, `…_pool_provider` |
| SA `github-deployer` and its roles | M8.4 (C9) | Terraform bootstrap, imported | `google_service_account`, `…_iam_member` |
| Email notification channel `AvivOps email` | M10.3 (C10) | **manual** (P6), referenced by ID | — |
| Alert policies `avivops-error-logged`, `avivops-container-restarts`, `avivops-left-running` | M10.3 (C10) | Terraform production, imported, from the JSON files | `google_monitoring_alert_policy` |
| Google-managed SSL certificate, LB, forwarding rules, NEGs, health checks | created **by GKE** from the Ingress (M7) | **GKE** (unchanged); neither Terraform nor Helm touches them directly | — |

### 2.2 Kubernetes (namespace `avivops`), all applied with `kubectl apply`

| Object | File | Phase 2 owner |
|---|---|---|
| Namespace `avivops` | `00-namespace.yaml` | Stays as it is (not in the chart; `helm --create-namespace` would only create it if missing) |
| ServiceAccount, SecretProviderClass, Deployment, BackendConfig, Service, ManagedCertificate, FrontendConfig | `10`–`51` | Helm release `avivops`, **adopted** (D21) |
| Ingress (exists only while live) | `60-ingress.yaml` | Helm, rendered only when `live: true` |

### 2.3 GitHub (stays manual; see 04)

GitHub App (`Iv23linHMZIiCHxJJEho`), its private key and webhook secret; repository ruleset `main` (`lint-test`, `image` required); environment `production` (branch `main`); environment secret `E2E_GITHUB_TOKEN` (expires 2027-03-15); test repository `avivops-sandbox`.

## 3. The gap

| Requirement | Today | Gap |
|---|---|---|
| GCP resources declared in GitHub (Terraform) | Created by hand; recorded in prose | No Terraform, no state, no drift detection; ~20 resources to import without recreating any |
| Workload declared with Helm | Plain YAML + an imperative script | No chart; `deploy.sh` decides the replicas and Ingress from the cluster's state, not from Git |
| GitHub Actions triggers both | Actions triggers `deploy.sh` only | No Terraform plan/apply in CI; CI identities can't manage infrastructure (by design: `github-deployer` is narrow) |
| Operations triggered by manifest changes | Pause/resume and secret IAM are CLI actions | Pause/resume must become a value in Git; IAM and the alert policies must become code |
| Representative changes tested | Image changes tested by E2E on every deploy | No infra or configuration change has ever gone through a pipeline |
| Manual prerequisites documented | Spread across the Phase 1 checklist | One list of what stays manual and why ([04](04-manual-prerequisites.md)) |

## 4. Constraints carried over

- **Public repository** (`avivamidor1/intelligent-pr-review-assistant`): Actions logs, job summaries and every committed value are public. No personal data (e.g. the alert email address) and no secret value may enter Terraform code, variables files, plan output or state outputs.
- **Cost control:** paused by default; only the static IP bills while paused (≈ $0.24/day). Phase 2 must not add an always-on cost beyond cents (a state bucket is ≈ free).
- **One environment** (production) plus the test repository.
- **`main` ruleset:** no direct pushes, required checks, no bypass. A pipeline can't commit back to `main`.
- **Certificate renewal window:** from 2026-12-29, before 2027-01-28, the load balancer must be up for a while. Phase 2 work should not disturb the `ManagedCertificate`.
- **Local tools** (verified 2026-12-18, M11.1): Terraform **1.17.3** and Helm **4.3.3**, installed with Homebrew and pinned (`brew pin`); `gcloud` 595.0.0 with `beta`, `kubectl` 1.36. On 2026-12-17 neither Terraform nor Helm was installed.

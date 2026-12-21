# 01 — Assessment: Phase 1 as the starting point for Phase 2

> AvivOps Phase 2 · Step A · written 2026-12-17
> Read-only assessment. Based on the repository at `75b5b51` (Phase 1 complete) and the Phase 1 records. The live GCP state was not queried when this was written. **M11 (2026-12-18) verified §2 with read-only `gcloud`/`kubectl` commands**: every row exists as described; additions and corrections are marked *Verified 2026-12-18 (M11)* below. The full inventory and the differences list are in [05-m11-plan.md](05-m11-plan.md#differences-from-01-filled-in-by-m113). **M13 (2026-12-21): every row below marked "Terraform production" is now in [`infra/production/`](../../../infra/production/) and in Terraform's state**, imported with no change to any resource ([07-m13-plan.md](07-m13-plan.md)); the AR cleanup JSON is gone; the secrets' label `app: avivops` is left unmanaged (M13.3).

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

Every row was created by hand in Phase 1 (checklist items in brackets). "Phase 2 owner" is the proposal from [02-architecture.md](02-architecture.md). Exact settings and IDs for the import code: [05-m11-plan.md, Inventory](05-m11-plan.md#inventory-filled-in-by-m112).

### 2.1 Google Cloud (project `aviv-517610`, number `936912439652`, region `us-central1`)

| Resource | Created in | Phase 2 owner | Terraform resource (proposed) |
|---|---|---|---|
| Project, billing link | before Phase 1 | **manual** (04) | — (referenced by ID) |
| Budget ₪70/month with email alerts | M6.3 (C2) | **manual** (P6) | — |
| APIs: `container`, `artifactregistry`, `secretmanager`, `compute`, `iam`, `iamcredentials`, `sts`, `dns`, `monitoring`, `logging` | M6.3 (C3) | Terraform (bootstrap: the ones CI auth needs; production: the rest) | `google_project_service` (`disable_on_destroy = false`). *Verified 2026-12-18 (M11):* all ten enabled. **`cloudresourcemanager` is not enabled** (decided in M12); 33 other APIs are on by default or through GKE and stay unmanaged |
| Artifact Registry repo `avivops` | M6.5 (C4) | Terraform production | `google_artifact_registry_repository`. *Verified 2026-12-18 (M11):* `DOCKER`, standard, description `AvivOps service images`, no labels, Google-managed key, vulnerability scanning off |
| AR cleanup policy (keep 10, delete > 30 days) | M8.4 (`deploy/artifact-registry-cleanup.json`, applied once) | Terraform production (`cleanup_policies` blocks); the JSON file is removed | same resource. *Verified 2026-12-18 (M11):* active (no dry run), identical to the JSON file |
| Autopilot cluster `avivops`, regional, Regular channel, Secret Manager add-on | M6.6 (C5, C7) | Terraform production, **imported** | `google_container_cluster` (`enable_autopilot`, `secret_manager_config`, `deletion_protection`). *Verified 2026-12-18 (M11):* as described; also network/subnet `default`, public endpoint without authorized networks, no maintenance window, no labels, created 2026-12-14T13:27:41Z |
| Secrets `github-webhook-secret`, `github-app-private-key`, `anthropic-api-key` (the secret objects) | M6.7 (C6) | Terraform production, imported | `google_secret_manager_secret`. *Verified 2026-12-18 (M11):* automatic replication; **each has the label `app: avivops`** (`labels` is non-authoritative, so omitting it shows no change. *M13.3:* declaring it planned an in-place update, because an import leaves `labels` empty in state, so it is **not declared**: the label stays, unmanaged); one enabled version each |
| Secret **values** (versions) | M6.7 | **manual, by design** (D18) | — never in Terraform |
| `roles/secretmanager.secretAccessor` per secret for the KSA principal `…/subject/ns/avivops/sa/avivops` | M6.7 (C7) | Terraform production | `google_secret_manager_secret_iam_member`. *Verified 2026-12-18 (M11):* the only binding on each secret |
| Global static IP `avivops-ip` (`34.117.122.90`) | M7.1 (C8) | Terraform production, imported | `google_compute_global_address`. *Verified 2026-12-18 (M11):* `EXTERNAL`, `IPV4`, `PREMIUM`, `RESERVED` while paused |
| Domain `avivops.com` (Cloud Domains registration) | before M7 (D1) | **manual** (a purchase) | —. *Verified 2026-12-18 (M11):* `ACTIVE`, automatic renewal, expires 2027-12-13 |
| Cloud DNS zone `avivops-com` (created with the registration) | before M7 (D2) | **manual**, read by Terraform | `data "google_dns_managed_zone"`. *Verified 2026-12-18 (M11):* public, **DNSSEC on**; only NS, SOA and the `api` A record; no CAA |
| A record `api.avivops.com → 34.117.122.90`, TTL 300 | M7.2 (D4) | Terraform production, imported | `google_dns_record_set` |
| WIF pool `github`, provider `github-actions` | M8.4, widened M9.3 (C9) | Terraform bootstrap, imported | `google_iam_workload_identity_pool`, `…_pool_provider`. *Verified 2026-12-18 (M11):* the condition checks `workflow_ref` with `startsWith` for `deploy.yml@` / `e2e.yml@`; mapping of `sub`, `repository_id`, `ref`, `environment`, `workflow_ref`; no allowed audiences; display names `GitHub Actions` (pool), `AvivOps GitHub deploy` (provider) |
| SA `github-deployer` and its roles | M8.4 (C9) | Terraform bootstrap, imported | `google_service_account`, `…_iam_member`. *Verified 2026-12-18 (M11):* three bindings at three levels: `container.developer` (project), `artifactregistry.writer` (**on the repository**), and `iam.workloadIdentityUser` on the SA for the pool's `attribute.repository_id/1451926991` principal set; no user-managed keys |
| Email notification channel `AvivOps email` | M10.3 (C10) | **manual** (P6), referenced by ID | —. *Verified 2026-12-18 (M11):* ID `17344398727356126793`, the only channel |
| Alert policies `avivops-error-logged`, `avivops-container-restarts`, `avivops-left-running` | M10.3 (C10) | Terraform production, imported, from the JSON files | `google_monitoring_alert_policy`. *Verified 2026-12-18 (M11):* IDs `3685052804821006049`, `13864507005300211662`, `3685052804821004748`; identical to the JSON files (the API omits `thresholdValue: 0`) |
| Google-managed SSL certificate, LB, forwarding rules, NEGs, health checks | created **by GKE** from the Ingress (M7) | **GKE** (unchanged); neither Terraform nor Helm touches them directly | —. *Verified 2026-12-18 (M11):* while paused only the certificate exists (`ACTIVE`, expires 2027-01-28); GKE's firewall rules `gke-avivops-92d32297-*` stay |

### 2.2 Kubernetes (namespace `avivops`), all applied with `kubectl apply`

| Object | File | Phase 2 owner |
|---|---|---|
| Namespace `avivops` | `00-namespace.yaml` | Stays as it is (not in the chart; `helm --create-namespace` would only create it if missing) |
| ServiceAccount, SecretProviderClass, Deployment, BackendConfig, Service, ManagedCertificate, FrontendConfig | `10`–`51` | Helm release `avivops`, **adopted** (D21). *Verified 2026-12-18 (M11):* all match the files except the Deployment's replicas (0) and image (`75b5b5172ab8`), both set by `deploy.sh`; every object has kubectl's last-applied annotation and no Helm metadata; no `Secret` objects in the namespace |
| Ingress (exists only while live) | `60-ingress.yaml` | Helm, rendered only when `live: true` |

### 2.3 GitHub (stays manual; see 04)

GitHub App (`Iv23linHMZIiCHxJJEho`), its private key and webhook secret; repository ruleset `main` (`lint-test`, `image` required); environment `production` (branch `main`); environment secret `E2E_GITHUB_TOKEN` (expires 2027-03-15); test repository `avivops-sandbox`.

## 3. The gap

| Requirement | Today | Gap |
|---|---|---|
| GCP resources declared in GitHub (Terraform) | Created by hand; recorded in prose | No Terraform, no state, no drift detection; **28 imports** without recreating anything (verified in M11: 10 APIs + 18 resources and bindings) |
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

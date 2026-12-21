# 05 — M11 plan (Step B): baseline & inventory

> Written 2026-12-18 · **Status: done 2026-12-18 (M11.0–M11.5).** Approved 2026-12-18, decisions 1–7 as written.
> Branch: `avivops/m11-baseline-inventory` (from `main` at `72933eb`).
> **M11 is read-only.** Against GCP and the cluster it runs only `describe`, `list`, `get-iam-policy` and `kubectl get`. Nothing is created, changed or deleted, and nothing is billed.

## Goal
M12 and M13 write Terraform `import` blocks that must match the live project **exactly**, or the first plan shows changes (or a replacement). M11 gives them verified facts: the tools installed at pinned versions, every resource in [01 §2](01-assessment.md#2-inventory-what-exists-and-who-created-it) confirmed or corrected with its identifier and the settings Terraform must reproduce, and a list of every difference from 01.

Deliverables: Terraform and Helm installed and their versions recorded; the inventory below (filled in by M11.2); the differences from 01 (M11.3), with 01 corrected; the inputs for M12/M13 Step B (M11.4); docs, roadmap status, one PR.

## Starting point (checked 2026-12-18, local and free)
- `main` = `origin/main` = `72933eb`; working tree clean; **843 passed**, `ruff check .` clean (re-run on this branch).
- **Installed:** Google Cloud SDK 595.0.0 with components `core`, `beta` 2026.12.04, `gke-gcloud-auth-plugin`, `kubectl` (client 1.36.7), `gsutil`, `bq`. **Not installed:** `alpha`, Terraform, Helm. Homebrew 7.0.21. `gcloud` project = `aviv-517610`; kube context = `gke_aviv-517610_us-central1_avivops` (no `get-credentials` needed).
- **Correction to the M10 note:** M10's starting point said the alert policies and the channel couldn't be listed because `alpha`/`beta` weren't installed. That was true at the start of M10, but M10.3 then **installed `beta`** (the channel needed it) and listed the policies with the **GA** `gcloud monitoring policies list`. Both are possible today without installing anything.
- **Latest stable releases** (checked today from HashiCorp's checkpoint API, GitHub releases and the Terraform Registry):

  | Tool | Latest stable | Released | Notes |
  |---|---|---|---|
  | Terraform | **1.17.3** | 2026-12-02 | Not in Homebrew core any more (since the licence change): installed from HashiCorp's tap `hashicorp/tap/terraform` |
  | Helm | **4.3.3** | 2026-12-06 | Homebrew core has 4.3.3. The 3.x line is still patched (3.22.2, same day), but D21 uses Helm 4's `--rollback-on-failure` |
  | Google provider `hashicorp/google` | **8.12.0** | 2026-11-17 | Recorded for M12; pinned there in `required_providers` and the committed `.terraform.lock.hcl` |

## Decisions (for your approval)

1. **Versions (README Q2): Terraform 1.17.3 and Helm 4.3.3**, exactly.
   - **Local:** `brew tap hashicorp/tap`, `brew install hashicorp/tap/terraform`, `brew install helm`, then `brew pin terraform helm` so a routine `brew upgrade` can't move them. If brew offers a different version than the table on the day you install, we stop and re-decide (not take whatever brew has).
   - **Where the pins land later:** `required_version = "1.17.3"` (exact) in both Terraform roots (M12/M13); the same exact version in CI's setup step (M14); Helm 4.3.3 in CI (M15). Exact rather than `~>`: the laptop (bootstrap, imports) and CI write the same state, so they move together, by PR.
   - **Recorded in:** this plan, and a "Tool versions" table in the Phase 2 README (the one place M12–M16 look up).
   - *Alternative:* the zip from `releases.hashicorp.com`, checked against `SHA256SUMS` and its signature. More steps for the same binary; the tap is HashiCorp's own.

2. **Alert policies and the channel: `gcloud`, no new component, no console.** The GA `gcloud monitoring policies list/describe` reads the policies; the already-installed `beta` reads the channel. The channel is read **only with an explicit `--format` projection** (`name`, `displayName`, `type`, `enabled`), never its `labels`, which hold the email address.
   - *Alternatives:* installing `alpha` (not needed: nothing here uses it); the console (nothing reviewable to record); the REST API with `curl` and a `fields=` mask (works, but gcloud does the same with the auth already set up).

3. **Who runs what:** you run the installs (M11.1, on your machine). **I run the read-only inventory commands** (M11.2) with your existing `gcloud` login, as I verified things read-only in M10. Your approval of this plan approves exactly the command list in [Inventory commands](#inventory-commands); anything outside it I ask first. Every command is free.

4. **Where the results go:**
   - **Committed:** the summary tables in this file (identifiers, settings Terraform must reproduce, differences). Names and IDs only.
   - **Not committed:** the raw `describe` / `get -o yaml` output, saved under `~/.avivops/m11-inventory/` (a new folder, `chmod 700`) so M12 and M13 can read it without re-running everything. Raw output contains things that don't belong in a public repository even when they aren't secret (IAM `etag`s, the cluster endpoint and CA certificate, the `kubectl` last-applied annotations).

5. **Personal data and secrets stay out, by construction:**
   - project IAM is read **filtered to service-account and `principal…` members** (the owner binding, which names you, is never printed);
   - the channel without `labels` (decision 2); the domain registration only as `state`, `expireTime` and the renewal method (no contacts);
   - secrets: `describe` and `get-iam-policy` only, and version **metadata** (number, state, date); never `versions access`;
   - Kubernetes `Secret` objects: names and types only (`kubectl get secrets`), never `-o yaml`.
   - Before each commit, a grep of the diff for `@` that isn't an `iam.gserviceaccount.com` address, and for anything that looks like a key or token.

6. **Scope of "what Terraform must reproduce":** for each resource, the fields that would show as a change or a replacement if the code left them out or got them wrong (e.g. the cluster's release channel, network, secret replication, the provider's mapping and condition, the IP's tier). Read-only/output fields (creation time, status, fingerprints) are recorded only where they prove "unchanged" later (cluster `createTime`, IP address, policy IDs, certificate expiry).

7. **01 is corrected in place** (M11.3), with each correction marked "verified 2026-12-18 (M11)". The approved decisions (02, P1–P9) aren't touched. If the inventory contradicts a decision (e.g. a setting that makes an import impossible as planned), I stop and report it instead of editing around it.

## Inventory commands
All `gcloud` commands use `--project aviv-517610`; region `us-central1`. Raw output goes to `~/.avivops/m11-inventory/<area>.yaml`.

| Area | Commands (read-only) | What M12/M13 need from it |
|---|---|---|
| Project | `projects describe` (`projectNumber`, `lifecycleState`) | the number in principals |
| APIs | `services list --enabled` | which of 01's ten are on; which others are on (auto-enabled by GKE etc.: recorded, not managed) |
| Artifact Registry | `artifacts repositories describe avivops`; `artifacts repositories get-iam-policy avivops` | format, mode, cleanup policies and dry-run flag, labels, KMS; `github-deployer`'s repository-level writer binding |
| Cluster | `container clusters describe avivops --location us-central1` | Autopilot, location, release channel, network/subnetwork, IP allocation, private/endpoint config, Secret Manager add-on, Workload Identity pool, logging/monitoring components, maintenance policy, labels, binary authorization, `createTime`, versions |
| Secrets | `secrets list`; `secrets describe` ×3; `secrets get-iam-policy` ×3; `secrets versions list` ×3 (metadata only) | replication, labels/annotations, rotation/expiry; the KSA principal's `secretAccessor` bindings; that each has an enabled version |
| Static IP | `compute addresses describe avivops-ip --global` | address, type, IP version, tier, status |
| DNS | `dns managed-zones describe avivops-com`; `dns record-sets list --zone avivops-com` | zone DNS name and visibility (data source); the `api` A record (TTL, value); no CAA records |
| Domain | `domains registrations describe avivops.com --format='value(state,expireTime,managementSettings.renewalMethod)'` | 04 P-4 (auto-renew), nothing more |
| WIF | `iam workload-identity-pools list/describe github`; `… providers list/describe github-actions` | pool settings; the provider's issuer, audiences, **attribute mapping and condition**, exactly |
| Service accounts | `iam service-accounts list`; `describe github-deployer@…`; `keys list --managed-by=user`; `get-iam-policy` | display name/description; no user keys; the `workloadIdentityUser` binding for the WIF principal set |
| Project IAM | `projects get-iam-policy` with `--flatten bindings[].members` and a filter on `serviceAccount:` / `principal` members | `github-deployer`'s project roles (`container.developer`) and any other non-Google binding |
| Monitoring | `monitoring policies list/describe` ×3; `beta monitoring channels list` (projection only); `logging metrics list` | the three policy IDs and every field vs `deploy/monitoring/*.json`; the channel ID; no log-based metrics |
| GKE-owned (record only) | `compute ssl-certificates list`; `forwarding-rules list`; `backend-services list`; `health-checks list`; `network-endpoint-groups list`; `firewall-rules list --filter=name~^k8s` | proof they're GKE's, the certificate expiry, nothing up while paused |
| Kubernetes | `kubectl get ns avivops -o yaml`; `kubectl -n avivops get sa,secretproviderclass,deploy,backendconfig,svc,managedcertificate,frontendconfig,ingress -o yaml`; `kubectl -n avivops get all,secrets,configmaps` (names only) | each object's labels/annotations (the M16 adoption must add Helm's), the live Deployment vs `30-deployment.yaml`, no `helm.sh/release.v1` secrets yet, state = paused |

## Subtasks (in order)

| # | Who | Subtask | Output | Depends on |
|---|---|---|---|---|
| **M11.0** | me | Commit this plan. | this file | your approval |
| **M11.1** | you, guided | **Install** Terraform 1.17.3 and Helm 4.3.3 (decision 1); I check `terraform version` / `helm version`. Record them here and in the README's "Tool versions"; 01 §4's "no local Terraform or Helm" corrected. | notes here, README | M11.0 |
| **M11.2** | me, read-only | **Inventory** (the command list above); raw output to `~/.avivops/m11-inventory/`; the summary tables in this file. | [Inventory](#inventory-filled-in-by-m112) | M11.0 |
| **M11.3** | me | **Reconcile** 01 with the inventory: a differences table here; 01 §2 corrected (decision 7); 04 P-4 updated with the domain's renewal setting. | this file, 01, 04 | M11.2 |
| **M11.4** | me | **Inputs for M12/M13 Step B:** per resource, the import ID and the exact values its block must carry (checked against the `hashicorp/google` 8.12.0 docs), and the open questions they raise (e.g. which root owns `github-deployer`'s **repository-level** AR binding when the repository itself is in `production`; the `job_workflow_ref` mapping). | this file | M11.3 |
| **M11.5** | me | **Docs and PR:** README status and tool versions, roadmap M11 ✅ as built, links checked, PR-readiness (pytest, ruff, the personal-data grep), push, one PR; then the M12 hand-off prompt. | docs, PR | M11.4 |

After each subtask: `uv run pytest`, `uv run ruff check .`, one commit, a short report, then I wait for your "continue". M11 adds no code, so the suite should stay at 843.

## Acceptance criteria
- `terraform version` = 1.17.3 and `helm version` = v4.3.3 locally; both pinned in brew; recorded in the README.
- Every resource in 01 §2.1–2.2 confirmed or corrected, with its identifier and the settings its Terraform block must reproduce.
- The WIF provider's mapping and condition, `github-deployer`'s bindings (project, repository, service-account level), the secrets' IAM, the AR cleanup policy and the three alert policy IDs recorded exactly.
- Every difference from 01 listed, and 01 corrected.
- Nothing in GCP or the cluster changed (the commands are read-only by verb); no personal data or secret value in the diff; 843 passed, `ruff check .` clean.

## Cost
Nothing. `describe`/`list`/`get-iam-policy` calls are free, the installs are local, and the workload stays paused (the static IP's ≈ $0.24/day runs anyway).

## Risks
- **A raw output leaks into the repository.** Mitigated: it's written outside the repository, and decision 5's grep runs before every commit.
- **The live state differs from what Phase 1 recorded** (e.g. a default GKE changed since M6). That's what M11 is for: the difference is recorded; if it affects an approved decision, I stop and ask.
- **Brew offers another version on install day.** We stop and re-decide (decision 1).

## Out of scope
Any Terraform or Helm code (M12, M13, M15); enabling an API (e.g. Billing Budget, to read the budget: it stays manual, P6); `kubectl diff` or any server-side dry run; the certificate-renewal window (from 2026-12-29).

---

## Implementation notes

### M11.1: tools installed (you, 2026-12-18)
- You ran `brew tap hashicorp/tap`, checked `brew info` (terraform 1.17.3, helm 4.3.3: as planned), then `brew install hashicorp/tap/terraform helm` and `brew pin terraform helm`.
- **Checked by me:** `terraform version` → `Terraform v1.17.3 on darwin_arm64`; `helm version` → `v4.3.3` (Go 1.27.4, Kubernetes client 1.37; `GitTreeState:"dirty"` is how Homebrew's source build reports itself, not a local change); `brew list --pinned` → `helm`, `terraform`.
- Recorded in the README's [Tool versions](README.md#tool-versions-pinned-m111) table; 01 §4's "no local Terraform or Helm" corrected.

### M11.2: read-only inventory (me, 2026-12-18)
- Ran the approved command list with your `gcloud` login and kube context; the summary is in [Inventory](#inventory-filled-in-by-m112) below. Nothing was created or changed (only `describe`, `list`, `get-iam-policy`, `kubectl get`), nothing billed.
- Raw output: 50 files in `~/.avivops/m11-inventory/` (folder `700`, files `600`), outside the repository.
- No personal data read into the summary: project IAM filtered to service accounts (user members by role only), the channel and the domain by projection only. No secret value read (`versions list` is metadata only), no Kubernetes `Secret` read as YAML (there are none).
- First findings for M11.3/M11.4: `cloudresourcemanager` is not enabled; the secrets carry a label `app: avivops`; the deployed image is now `75b5b5172ab8`; the WIF provider has a display name and no audiences; the cluster has no maintenance window and no labels.

### M11.5: docs and PR (me, 2026-12-18)
- Phase 2 README (status, this file in the table), roadmap M11 ✅ as built.
- **Every M12 design question stays open** (your instruction): M12 Step B presents each with its alternatives and trade-offs, checked against the current Google and Terraform docs, for your explicit approval before any code.

### Carried forward from M11
- **M12 Step B:** the seven open questions in [Inputs for M12/M13](#open-questions-for-m12-step-b), each with alternatives, trade-offs and your approval.
- **From 2026-12-29, before 2027-01-28:** certificate renewal (live window), plus Phase 1's deferred live-path deploy and live rollback (README Q3: possibly together with M16/M17).
- **Before 2027-03-15:** renew the E2E token.
- **Raw inventory** in `~/.avivops/m11-inventory/` (local only); M12/M13 re-read the live state before writing import blocks anyway.
- **Observations outside Phase 2:** `default-allow-ssh`/`-rdp` open to the internet on the `default` network; the Compute Engine default SA has `roles/editor`.
- Anthropic spend limit still not set (from M10).

## Inventory (filled in by M11.2)
Read 2026-12-18 with the approved commands only (read-only, free). Raw output: `~/.avivops/m11-inventory/` (`chmod 700`/`600`, not committed). One deviation from the command list: the first project-IAM filter (a regex) matched nothing, so it was re-run with `bindings.members:serviceAccount OR bindings.members:principal`, plus the **roles** (not the names) of user members. `kubectl get -o yaml` doesn't print `managedFields`, so field managers weren't read.

### Project and APIs
- `aviv-517610`, number `936912439652`, `ACTIVE`.
- **43 APIs enabled.** All ten from 01 are on: `artifactregistry`, `compute`, `container`, `dns`, `iam`, `iamcredentials`, `logging`, `monitoring`, `secretmanager`, `sts`. Also on, relevant to Terraform: `serviceusage`, `storage` (+ `storage-api`, `storage-component`), `domains`, `containerfilesystem`. The other 29 were enabled by default with the project or by GKE (BigQuery ×9, `analyticshub`, `apptopology`, `autoscaling`, `backupdr`, `cloudapis`, `cloudbuild`, `cloudtrace`, `containerregistry`, `dataform`, `dataplex`, `datastore`, `file`, `gkebackup`, `networkconnectivity`, `oslogin`, `pubsub`, `servicemanagement`, `servicenetworking`, `sql-component`, `telemetry`).
- **Not enabled: `cloudresourcemanager.googleapis.com`** (nor `billingbudgets`, `containerscanning`).

### Artifact Registry `projects/aviv-517610/locations/us-central1/repositories/avivops`
| Field | Value |
|---|---|
| format / mode | `DOCKER` / `STANDARD_REPOSITORY` |
| description | `AvivOps service images` |
| labels | none |
| encryption | Google-managed key |
| cleanup policies | `delete-older-than-30d`: `DELETE`, `tagState: ANY`, `olderThan: 2592000s`; `keep-10-most-recent`: `KEEP`, `mostRecentVersions.keepCount: 10` (both match `deploy/artifact-registry-cleanup.json`) |
| cleanup dry run | not set (policies active) |
| vulnerability scanning | `SCANNING_DISABLED` (the `containerscanning` API is off) |
| created | 2026-12-14T13:16:00Z |
| IAM (repository) | `roles/artifactregistry.writer` → `serviceAccount:github-deployer@aviv-517610.iam.gserviceaccount.com` (the only binding) |

### Cluster `projects/aviv-517610/locations/us-central1/clusters/avivops`
| Field | Value |
|---|---|
| mode, location | Autopilot, regional `us-central1` (zones a, b, c, f) |
| created / initial version | **2026-12-14T13:27:41Z** / `1.36.6-gke.1146000` (current master and nodes the same) |
| release channel | `REGULAR` |
| tier | `enterpriseConfig.clusterTier: STANDARD` |
| network / subnetwork | `default` / `default` (`projects/aviv-517610/regions/us-central1/subnetworks/default`) |
| IP allocation | VPC-native; pods `10.47.128.0/17` (secondary range `gke-avivops-pods-92d32297`, created by GKE), services `34.118.224.0/20`; `IPV4` |
| datapath / DNS | `ADVANCED_DATAPATH`; `CLOUD_DNS`, cluster scope, `cluster.local` |
| control-plane access | public IP endpoint enabled, **no authorized networks**; DNS endpoint present, external traffic **off**; private endpoint `10.128.0.2` |
| Secret Manager add-on | `secretManagerConfig.enabled: true` (no rotation config) |
| Workload Identity | `aviv-517610.svc.id.goog` |
| Gateway API | `CHANNEL_STANDARD` (Autopilot default) |
| logging / monitoring | `SYSTEM_COMPONENTS`, `WORKLOADS` / system + Autopilot default set, Managed Prometheus on, advanced datapath metrics on |
| security posture | `BASIC`; shielded nodes on; database encryption `DECRYPTED` (Google default); no Binary Authorization field |
| maintenance policy | **none** (no window, no exclusions) |
| resource labels | **none** |
| node pools | Autopilot-managed (node auto-provisioning; nodes use the Compute Engine default SA, `serviceAccount: default`) |

Deletion protection is a Terraform-side setting; GKE's describe shows none.

### Secrets (`projects/936912439652/secrets/<name>`)
| Secret | Created | Replication | Labels | Rotation / expiry | Versions | IAM |
|---|---|---|---|---|---|---|
| `github-webhook-secret` | 2026-12-14T13:38:35Z | automatic | `app: avivops` | none | 1, enabled | |
| `github-app-private-key` | 2026-12-14T13:38:48Z | automatic | `app: avivops` | none | 1, enabled | |
| `anthropic-api-key` | 2026-12-14T13:40:59Z | automatic | `app: avivops` | none | 1, enabled | |

IAM, identical on all three, the only binding: `roles/secretmanager.secretAccessor` → `principal://iam.googleapis.com/projects/936912439652/locations/global/workloadIdentityPools/aviv-517610.svc.id.goog/subject/ns/avivops/sa/avivops`.

### Static IP and DNS
- **`avivops-ip`** (`projects/aviv-517610/global/addresses/avivops-ip`, id `5757557045206036738`): `34.117.122.90`, `EXTERNAL`, `IPV4`, `PREMIUM`, description empty, no labels, `RESERVED` (paused), created 2026-12-14T15:49:02Z.
- **Zone `avivops-com`** (id `8740472270630870261`): `avivops.com.`, public, **DNSSEC on** (`nsec3`), Cloud Logging off, name servers `ns-cloud-c1…c4.googledomains.com.`, description `DNS zone for domain: avivops.com`.
- **Records:** `NS` and `SOA` at the apex (the zone's own); **`api.avivops.com.` `A` `34.117.122.90`, TTL 300**. No CAA, no other records.
- **Domain registration** `avivops.com`: `ACTIVE`, expires 2027-12-13T10:31:14Z, `AUTOMATIC_RENEWAL`.

### Workload Identity Federation
- Pools in the project: **`github`** (display name `GitHub Actions`, `ACTIVE`, no description, not disabled), plus three Google-managed `SYSTEM_TRUST_DOMAIN` pools (`aviv-517610.svc.id.goog` for GKE, `default.global.proj-936912439652.system.id.goog`, `agents.global.proj-936912439652.system.id.goog`): not ours, not managed.
- **Provider** `projects/936912439652/locations/global/workloadIdentityPools/github/providers/github-actions` (the only one in `github`), display name `AvivOps GitHub deploy`, `ACTIVE`:
  - issuer `https://token.actions.githubusercontent.com`; **no `allowedAudiences`** (the default audience);
  - mapping: `google.subject = assertion.sub`, `attribute.repository_id = assertion.repository_id`, `attribute.ref = assertion.ref`, `attribute.environment = assertion.environment`, `attribute.workflow_ref = assertion.workflow_ref`;
  - condition, exactly:
    ```
    assertion.repository_id == '1451926991' && assertion.ref == 'refs/heads/main' && assertion.environment == 'production' && (assertion.workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/deploy.yml@') || assertion.workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/e2e.yml@'))
    ```

### Service accounts and IAM
- **Service accounts:** `github-deployer@aviv-517610.iam.gserviceaccount.com` (display name `GitHub Actions deploy (AvivOps)`, no description, enabled, unique ID `117173990319423448024`, **0 user-managed keys**) and the Compute Engine default SA `936912439652-compute@developer.gserviceaccount.com`.
- **`github-deployer`'s bindings, all three levels:**
  | Level | Role | Member |
  |---|---|---|
  | Project | `roles/container.developer` | the SA |
  | AR repository `avivops` | `roles/artifactregistry.writer` | the SA |
  | The SA itself | `roles/iam.workloadIdentityUser` | `principalSet://iam.googleapis.com/projects/936912439652/locations/global/workloadIdentityPools/github/attribute.repository_id/1451926991` |
- **Project IAM, other members:** Google service agents (Artifact Registry, Cloud Build ×2, Compute ×2, GKE ×2, Container Registry, Filestore, Network Connectivity, Pub/Sub, Service Networking); the Compute Engine default SA with **`roles/editor`** (the project default); **two user bindings, `roles/owner` and `roles/editor`** (names not read). No `principal…` members and no conditional bindings at project level.

### Monitoring
| Policy | ID (`projects/aviv-517610/alertPolicies/…`) | Condition ID | Severity | Enabled | vs the repository JSON |
|---|---|---|---|---|---|
| `avivops-error-logged` | `3685052804821006049` | `3685052804821007274` | ERROR | yes | identical |
| `avivops-container-restarts` | `13864507005300211662` | `13864507005300209005` | ERROR | yes | identical, except the API omits `thresholdValue: 0` (the default) |
| `avivops-left-running` | `3685052804821004748` | `3685052804821005973` | WARNING | yes | identical |

All three: combiner `OR`, no user labels, one channel. Compared field by field, ignoring the server-set `name`s, `creationRecord`, `mutationRecord` and the channel list.
- **Channel:** `projects/aviv-517610/notificationChannels/17344398727356126793`, `AvivOps email`, type `email`, enabled (the only channel; labels not read).
- **Log-based metrics:** none.

### GKE-owned, while paused (record only)
- SSL certificate `mcrt-6c9eccf6-f518-4b10-8e07-eb7230289829`: managed, `api.avivops.com`, `ACTIVE`, **expires 2027-01-28T16:07:53Z**.
- No forwarding rules, target proxies, URL maps, backend services, health checks or NEGs (all deleted with the Ingress at the last pause).
- Firewall rules: GKE's `gke-avivops-92d32297-all` and `-vms`; the `default` network's four `default-allow-*` rules (`icmp`, `internal`, `rdp`, `ssh`; the last three from `0.0.0.0/0` except internal). None are ours to manage.

### Kubernetes (namespace `avivops`)
- **State: paused.** Deployment `avivops`: `replicas: 0`, image **`…/avivops:75b5b5172ab8`** (the M10 merge, `75b5b51`), revision 10, 8 old ReplicaSets (Kubernetes default history of 10). No Ingress, no pods.
- **No `Secret` objects at all** (so no `helm.sh/release.v1` yet); one ConfigMap, `kube-root-ca.crt`.
- Every object below has the label `app.kubernetes.io/name: avivops` and kubectl's `last-applied-configuration` annotation, and **no Helm labels or annotations**:

  | Object | Created | Live vs `deploy/k8s/` |
  |---|---|---|
  | Namespace `avivops` | 2026-12-14T13:58:07Z | same |
  | ServiceAccount `avivops` | 2026-12-14T13:58:08Z | same |
  | SecretProviderClass `avivops-secrets` | 2026-12-14T13:58:09Z | same |
  | Deployment `avivops` | 2026-12-14T13:58:09Z | `replicas` 0 (file: 1) and the image tag (file: bootstrap tag `ef5a8ee13eb3`): both expected, set by `deploy.sh`. Autopilot added `autopilot.gke.io/resource-adjustment` (adds `ephemeral-storage: 1Gi` request and limit) and `autopilot.gke.io/warden-version` |
  | Service `avivops` | 2026-12-14T13:58:10Z | same (`cloud.google.com/neg: {"ingress":true}`, `backend-config: {"default": "avivops"}`) |
  | BackendConfig `avivops` | 2026-12-14T16:07:48Z | same |
  | ManagedCertificate `avivops` | 2026-12-14T16:07:50Z | same; status `Active`, certificate `mcrt-6c9eccf6-…` |
  | FrontendConfig `avivops` | 2026-12-14T16:07:50Z | same |
  | Ingress `avivops` | — | absent (paused), as expected |

### M11.3: reconciled with 01 (me, 2026-12-18)
- 15 differences below; none contradicts an approved decision (P1–P9, D14–D25), so no decision is reopened. Two feed M12 Step B directly: `cloudresourcemanager` (#1) and the per-workflow WIF trust (#6).
- 01 updated in place: header, every §2 row (marked), §3's import count. 04 P-4: automatic renewal confirmed.
- Your answer: both user bindings are expected.

## Differences from 01 (filled in by M11.3)
**Every resource in 01 §2.1–2.2 exists as described**: no resource is missing, renamed or in another location, and nothing exists that 01 should have listed and didn't. The differences are corrections of stale statements and settings 01 didn't record. Each one is marked *Verified 2026-12-18 (M11)* in 01.

| # | Area | 01 said | Live (2026-12-18) | Kind | Matters for |
|---|---|---|---|---|---|
| 1 | APIs | the ten APIs Phase 1 enabled | all ten on; **`cloudresourcemanager` off**; 33 others on (defaults, GKE) | addition | M12: whether to enable it (Terraform's project-level IAM and `google_project_service` usually call it) |
| 2 | Imports | "~20 resources to import" | **28**: 10 APIs + 6 bootstrap (pool, provider, SA, 3 SA bindings) + 12 production (AR, cluster, 3 secrets, 3 secret bindings, IP, A record, 3 policies) *(corrected in M13.3: that list is **13**, P1–P13, so 29 in all)* | correction | M12/M13 acceptance counts |
| 3 | Secrets | name, replication not stated | automatic replication, **label `app: avivops`** on all three | addition | M13: put the label in code so Terraform manages it. Leaving it out would **not** show a change (`labels` is non-authoritative since provider 5; checked in M11.4): it would just stay unmanaged |
| 4 | WIF provider | condition: repository ID, `main`, `deploy.yml`/`e2e.yml`, `production` | same, written with `workflow_ref.startsWith('…/deploy.yml@')` / `e2e.yml@`; five mapped attributes; no allowed audiences; display names on pool and provider | addition (exact text) | M12: the import block, verbatim |
| 5 | `github-deployer` | "AR writer on `avivops`, `container.developer`" | those two (the writer **at repository level**) **plus `iam.workloadIdentityUser` on the SA** for the principal set `attribute.repository_id/1451926991`; display name `GitHub Actions deploy (AvivOps)`; no user keys | addition | M12: three bindings, not two; which root holds the repository-level one (M11.4) |
| 6 | WIF trust | the condition restricts workflows | the SA binding trusts the **whole repository** (`repository_id`); the provider's condition is what narrows it to `main`/`production`/two workflows | **risk for M12** | M12/D19: a `principalSet` is **pool-wide**, not per provider. A new provider in pool `github` that maps `repository_id` (e.g. the planner's, which accepts any ref) would let a PR workflow impersonate `github-deployer`. M12 must either put new providers in a separate pool, or narrow `github-deployer`'s binding (e.g. to an attribute only its provider maps), and prove it |
| 7 | Cluster | Autopilot, regional, Regular, Secret Manager add-on | same; also `default` network, public endpoint without authorized networks, DNS endpoint with external traffic off, no maintenance window, no labels, tier `STANDARD` | addition | M13: the import; R7 (a maintenance window) is a real addition, not a change of an existing one |
| 8 | DNS zone | public zone, read by Terraform | public, **DNSSEC on** | addition | none (data source only; must stay manual) |
| 9 | Domain | "check the auto-renew setting" (04 P-4) | **automatic renewal on**, expires 2027-12-13 | resolved | 04 P-4 updated |
| 10 | AR repository | repo + cleanup policy | cleanup active (not dry run), identical to the JSON; description `AvivOps service images`; scanning off | addition | M13 |
| 11 | Alert policies | created from the JSON files | identical to the files; the API omits `thresholdValue: 0` | confirmed (one detail) | M13: the `jsondecode` mapping must treat a missing `thresholdValue` as 0 |
| 12 | Deployed image | (not in 01; M10 recorded `5aa1878e9eb2`) | `75b5b5172ab8` (the M10 merge's deploy), revision 10 | stale elsewhere | M16: the adoption starts from this tag (or whatever is deployed then) |
| 13 | Kubernetes objects | applied with `kubectl apply` | all match the files except replicas/image; kubectl's last-applied annotation on each; Autopilot's `resource-adjustment` annotation on the Deployment; no Helm metadata; **no `Secret` objects** | addition | M16: adoption metadata; Helm's first release Secret will be the namespace's first Secret |
| 14 | GKE-owned | certificate, LB, NEGs, health checks | while paused only the certificate (`ACTIVE`, expires 2027-01-28) and GKE's firewall rules exist | confirmed | none |
| 15 | Project IAM | (not in 01) | Google service agents; the Compute Engine default SA with `roles/editor`; two user bindings (`roles/owner`, `roles/editor`), **confirmed expected by you** | addition | none: not managed by Terraform (bootstrap adds only `_iam_member`s, never an authoritative policy) |

**Observations, not differences, outside Phase 2's scope:** the `default` network's `default-allow-ssh` and `default-allow-rdp` rules are open to `0.0.0.0/0`, and the Compute Engine default SA (used by Autopilot's nodes) has `roles/editor`. Both are GCP project defaults; nothing of ours uses SSH/RDP. Recorded only; changing them isn't part of Phase 2.

**Not checked (by design):** the budget (P6; its API is off), the GitHub settings in 01 §2.3 (not GCP; unchanged since M9/M10).

### M11.4: inputs for M12/M13 (me, 2026-12-18)
- Import IDs for all 28, the exact values, and seven open questions for M12 Step B, below. The import formats and the attribute notes were checked against the provider's 8.12.0 docs (`website/docs/r/*` at tag `v8.12.0`) and Context7.
- **Correction to M11.3, row 3:** `labels` on the secrets is non-authoritative (8.12.0 docs), so leaving `app: avivops` out of the code wouldn't show as a change; it would stay unmanaged. Row 3 and 01 corrected.
- **The WIF decision is left open, as you asked:** three pools with one provider each is the recommendation (Q1), to be decided in M12 Step B after checking Google's documentation.
- Not verified: whether `cloudresourcemanager` is actually needed (Q2: the first plan shows it), and the `older_than` format (M13).

## Inputs for M12/M13 (filled in by M11.4)
Checked against the `hashicorp/google` **8.12.0** docs (the provider's `website/docs` at tag `v8.12.0`, and Context7). M12/M13 Step B re-check anything they rely on. Values below come from the [Inventory](#inventory-filled-in-by-m112); "exact" means copy it character for character.

### Import IDs (28)
All 28 use the `id` form of an `import` block (Terraform ≥ 1.5). 1.17.3 also accepts `identity` blocks (Terraform ≥ 1.12), but the `id` strings are shorter to review. Project `aviv-517610`; the provider normalises the short forms to these.

**Bootstrap root (M12): 6 resources + the APIs it takes**
| # | Resource type | Import `id` |
|---|---|---|
| B1 | `google_iam_workload_identity_pool` | `projects/aviv-517610/locations/global/workloadIdentityPools/github` |
| B2 | `google_iam_workload_identity_pool_provider` | `projects/aviv-517610/locations/global/workloadIdentityPools/github/providers/github-actions` |
| B3 | `google_service_account` | `projects/aviv-517610/serviceAccounts/github-deployer@aviv-517610.iam.gserviceaccount.com` |
| B4 | `google_service_account_iam_member` (workload identity user) | `projects/aviv-517610/serviceAccounts/github-deployer@aviv-517610.iam.gserviceaccount.com roles/iam.workloadIdentityUser principalSet://iam.googleapis.com/projects/936912439652/locations/global/workloadIdentityPools/github/attribute.repository_id/1451926991` |
| B5 | `google_project_iam_member` | `aviv-517610 roles/container.developer serviceAccount:github-deployer@aviv-517610.iam.gserviceaccount.com` |
| B6 | `google_artifact_registry_repository_iam_member` (**root open**, Q3 below) | `projects/aviv-517610/locations/us-central1/repositories/avivops roles/artifactregistry.writer serviceAccount:github-deployer@aviv-517610.iam.gserviceaccount.com` |

**APIs: 10 `google_project_service`, split between the roots in M12 Step B (Q4)**
`aviv-517610/<service>` for each of `artifactregistry`, `compute`, `container`, `dns`, `iam`, `iamcredentials`, `logging`, `monitoring`, `secretmanager`, `sts` (`.googleapis.com`). `disable_on_destroy`: unset or `false` leaves the API enabled when the resource is removed (8.12.0 docs); set `false` explicitly anyway, as 01 planned.

**Production root (M13): 12 resources** *(corrected in M13.3: 13, P1–P13)*
| # | Resource type | Import `id` |
|---|---|---|
| P1 | `google_artifact_registry_repository` | `projects/aviv-517610/locations/us-central1/repositories/avivops` |
| P2 | `google_container_cluster` | `projects/aviv-517610/locations/us-central1/clusters/avivops` |
| P3–P5 | `google_secret_manager_secret` ×3 | `projects/aviv-517610/secrets/github-webhook-secret`, `…/github-app-private-key`, `…/anthropic-api-key` |
| P6–P8 | `google_secret_manager_secret_iam_member` ×3 | `projects/aviv-517610/secrets/<name> roles/secretmanager.secretAccessor principal://iam.googleapis.com/projects/936912439652/locations/global/workloadIdentityPools/aviv-517610.svc.id.goog/subject/ns/avivops/sa/avivops` |
| P9 | `google_compute_global_address` | `projects/aviv-517610/global/addresses/avivops-ip` |
| P10 | `google_dns_record_set` | `projects/aviv-517610/managedZones/avivops-com/rrsets/api.avivops.com./A` |
| P11–P13 | `google_monitoring_alert_policy` ×3 | `projects/aviv-517610/alertPolicies/3685052804821006049` (error-logged), `…/13864507005300211662` (container-restarts), `…/3685052804821004748` (left-running) |

Read, not imported: `data "google_dns_managed_zone"` `avivops-com`; the channel ID `projects/aviv-517610/notificationChannels/17344398727356126793` as a `terraform.tfvars` value.

### Values the blocks must carry
| Resource | Exact values | Provider notes (8.12.0) |
|---|---|---|
| B1 pool `github` | display name `GitHub Actions`; no description; not disabled | |
| B2 provider `github-actions` | display name `AvivOps GitHub deploy`; issuer `https://token.actions.githubusercontent.com`; no `allowed_audiences`; the 5-attribute mapping and the condition **exact**, from [WIF](#workload-identity-federation) | the condition is one string; keep GitHub's single quotes |
| B3 `github-deployer` | account ID `github-deployer`; display name `GitHub Actions deploy (AvivOps)`; no description | no keys resource |
| P1 AR `avivops` | `us-central1`, `DOCKER`, standard mode, description `AvivOps service images`; `cleanup_policies` `delete-older-than-30d` (`DELETE`, `tag_state = "ANY"`, `older_than = "2592000s"`) and `keep-10-most-recent` (`KEEP`, `most_recent_versions { keep_count = 10 }`); dry run off | `cleanup_policy_dry_run` exists: set it `false`. The API may print `older_than` as `2592000s`; whether `"30d"` plans clean is checked in M13 |
| P2 cluster | `enable_autopilot = true`, `us-central1`, `REGULAR`, `secret_manager_config { enabled = true }`, network/subnetwork `default`, WI pool `aviv-517610.svc.id.goog` (Autopilot's default) | **`deletion_protection` is a Terraform-only field** (the 8.12.0 docs: destroy succeeds only if it's `false` in state); set it `true` explicitly. Draft with `-generate-config-out` and trim (roadmap M13.3) |
| P3–P5 secrets | `replication { auto {} }`; `labels = { app = "avivops" }` | `labels` and `annotations` are **non-authoritative**: only what's in the config is managed (`effective_labels` shows all) |
| P9 IP | `avivops-ip`, `EXTERNAL`, `IPV4`, description empty | the tier of a global address is always `PREMIUM`; the IP itself can't be set, only read |
| P10 A record | `api.avivops.com.` (trailing dot), `A`, TTL 300, `["34.117.122.90"]`, zone `avivops-com` | rrdatas from the IP resource's `address` |
| P11–P13 policies | from `deploy/monitoring/*.json`; combiner `OR`; the channel by ID | the live `container-restarts` has no `thresholdValue` (0 is omitted): the mapping must send 0 or leave it out consistently; condition IDs are server-set (`13864507005300209005`, `3685052804821005973`, `3685052804821007274`) |

### Open questions for M12 Step B
1. **WIF trust between identities.** *Recommendation: three pools, one provider each.* `github` keeps `github-actions` and `github-deployer`'s binding unchanged (imported, B1–B4); a new pool for `github-terraform` (condition: repository ID, `refs/heads/main`, environment `production`, the reusable `infra.yml`); a new pool for `github-planner` (repository ID, any ref, read-only roles). An offline policy test enforces "one provider per pool, and every `workloadIdentityUser` binding names one pool". *Alternative:* narrow `github-deployer`'s binding to an attribute only its provider maps (changes the live provider and binding in M12; the subject claim can't separate the deployer from `github-terraform`, both being `main` + `production`). **The decision stays open** until M12 Step B has checked, in Google's docs: that a `principalSet` is scoped to the pool, not the provider; the pool and provider limits per project; the 30-day soft delete of pools and providers (name reuse); how to put `job_workflow_ref` in the mapping and the condition for a reusable workflow.
2. **`cloudresourcemanager.googleapis.com`** is off. The provider may need it for project-level IAM reads and `google_project_service`; M12 checks with the first plan and, if needed, enables it (one bootstrap resource, or one `gcloud services enable` by you before the first apply, recorded in 04).
3. **Which root holds B6** (`github-deployer`'s writer binding on the repository): bootstrap owns the identity, production owns the repository. Options: bootstrap, referencing the repository by name (identities and their grants in one place, D15); or production (resource-level IAM stays with the resource; but then CI's apply identity can grant on the repository). Recommendation for Step B: bootstrap, consistent with D15.
4. **APIs per root:** which of the ten belong to bootstrap (`iam`, `iamcredentials`, `sts`, and `storage` for the bucket, already on) and which to production; and whether `serviceusage`/`cloudresourcemanager` are managed at all.
5. **The state bucket:** name (globally unique; e.g. `aviv-517610-tfstate`), location (`us-central1`), and the settings from D16.
6. **Provider pin:** `version = "8.12.0"` exact (matching decision 1 for Terraform) or `~> 8.12`; the lock file is committed either way.
7. **New identities' roles** (D19): confirm that the planner's `roles/viewer` + `roles/iam.securityReviewer` can't read secret **values** (they shouldn't: that's `secretmanager.secretAccessor`), and list `github-terraform`'s roles per managed service.

### Inputs for M13 Step B (for later)
- The cluster import is the riskiest: start from `-generate-config-out`, then remove every computed or default field until the plan says *1 to import, 0 to change*.
- The alert-policy mapping and `thresholdValue` (above); P5's fallback to HCL if the `jsondecode` mapping is awkward.
- `older_than` format for the cleanup policy; the secrets' label.
- `terraform.tfvars`: project, region, names, channel ID; nothing personal.

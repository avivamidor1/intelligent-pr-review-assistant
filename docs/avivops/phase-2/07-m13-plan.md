# 07 — M13 plan (Step B): Terraform production stack (imports)

> Written 2026-12-20 · **Status: done 2026-12-21 (M13.0–M13.6).** Approved 2026-12-20, decisions 1–9 as written (incl. decision 2: my read-only `terraform plan -lock=false` runs in `infra/production/`). One choice made during M13.3: the secrets' `labels` left out (your option A). Import count corrected to **20** (13 resources + 7 APIs). Production imported 2026-12-21: 20 imported, 0 changed; no GCP resource modified.
> Branch: `avivops/m13-terraform-production` (from `main` at `85cd39d`).
> **M13 changes only Terraform state.** Every resource below already exists and is imported; the acceptance bar is *20 to import, 0 to add, 0 to change, 0 to destroy* (*corrected in M13.3*: 05's production list P1–P13 is **13** resources, not the 12 that 05, 06 and this plan first said; 7 APIs + 13 = 20). The plan and the apply are yours, locally, with your existing ADC (04 N-3). Kept proportionate for a solo project, as trimmed in M12.0b.

## Goal
`infra/production/` describes, and Terraform's state then owns, the 7 production APIs and the 13 resources of [05](05-m11-plan.md#import-ids-28) (P1–P13): the Artifact Registry repository with its cleanup policies, the Autopilot cluster, the three secret objects and their `secretAccessor` members, the static IP, the `api` A record, and the three alert policies. Nothing is created, changed or destroyed in GCP.

Acceptance (roadmap M13): the first plan = 20 import / 0 add / 0 change / 0 destroy; after the apply, `terraform plan` = no changes; the cluster's `createTime`, the IP address, the certificate and the alert-policy IDs unchanged.

## Starting point (checked 2026-12-20, read-only and free)
- `main` = `origin/main` = `85cd39d`; working tree clean; branch created. Terraform 1.17.3 locally. Your ADC file exists (mode `600`; only its existence was checked); `gcloud` project `aviv-517610`.
- **Live state re-read** with `describe`/`list`/`get-iam-policy` only (raw output in `~/.avivops/m13-live/`, `700`/`600`, outside the repository). **No difference from the M11 inventory** in anything M13 imports:

  | Resource | Re-read today |
  |---|---|
  | 7 production APIs | all enabled (44 APIs on in all: M11's 43 + `cloudresourcemanager`, enabled in M12.4) |
  | AR `avivops` | `DOCKER`, standard, description `AvivOps service images`, no labels, Google-managed key; cleanup `delete-older-than-30d` (`DELETE`, `ANY`, `2592000s`) and `keep-10-most-recent` (`KEEP`, 10); no dry-run flag; scanning disabled |
  | Cluster `avivops` | `createTime` **2026-12-14T13:27:41Z** (unchanged), Autopilot, `us-central1`, `REGULAR`, `default`/`default`, Secret Manager add-on on, WI pool `aviv-517610.svc.id.goog`, tier `STANDARD`, no labels, no maintenance window, `1.36.6-gke.1146000` |
  | Secrets ×3 | automatic replication, label `app: avivops`; IAM on each: only `secretAccessor` → the KSA principal `…/aviv-517610.svc.id.goog/subject/ns/avivops/sa/avivops` |
  | `avivops-ip` | `34.117.122.90`, `EXTERNAL`, `IPV4`, `PREMIUM`, empty description, `RESERVED` (paused) |
  | DNS | zone `avivops-com` public, DNSSEC on; `api.avivops.com.` `A` `34.117.122.90` TTL 300; apex `NS`/`SOA` only |
  | Alert policies | the same three IDs; field by field equal to `deploy/monitoring/*.json` (ignoring server-set names and records), except `container-restarts` has no `thresholdValue` (0 omitted); each has one channel, no user labels |
  | Channel | the same single channel ID (read by projection: name, display name, type, enabled; never its labels) |
  | GKE-owned | certificate `mcrt-6c9eccf6-…` `ACTIVE`, expires 2027-01-28; no forwarding rules (paused) |

## Sources (checked 2026-12-20)
| # | Source | Used for |
|---|---|---|
| S1 | `hashicorp/terraform-provider-google` `website/docs/r/` at tag **v8.12.0**: `container_cluster`, `artifact_registry_repository`, `monitoring_alert_policy`, `secret_manager_secret(_iam)`, `compute_global_address`, `dns_record_set`, `google_project_service` | arguments, defaults, import formats (all 19 IDs in 05 still valid) |
| S2 | the provider's source at v8.12.0: `resource_container_cluster.go` (importer), `resource_artifact_registry_repository.go` | the cluster importer **sets `deletion_protection = true` in state** (so `true` in code shows no diff); `older_than` has a duration diff-suppress that accepts `30d` and `2592000s` alike |
| S3 | the M11 inventory and today's re-read (above) | the values the blocks must carry |

New since M11/M12 in 8.12.0, noted: many resources (AR, IP, DNS record, secrets, APIs, alert policies, the cluster) gained a Terraform-only **`deletion_policy`** argument (`DELETE` default, `PREVENT`, `ABANDON`); secrets also have a Terraform-only `deletion_protection` (default `false`). Decision 4 says why M13 doesn't use them.

---

## Decisions (approved 2026-12-20)

### Decision 1 — Layout of `infra/production/` (02 §3)
| File | Contents |
|---|---|
| `versions.tf` | `required_version = "1.17.3"`, `hashicorp/google` `8.12.0` exact (as bootstrap) |
| `backend.tf` | `gcs`, bucket `aviv-517610-tfstate`, **prefix `production`**: present from the start (the bucket exists) |
| `providers.tf`, `variables.tf`, `terraform.tfvars` | project ID, project number, region, the notification channel's **ID** (`projects/aviv-517610/notificationChannels/…`): identifiers only |
| `apis.tf` | the 7 `google_project_service`, `disable_on_destroy = false` |
| `registry.tf` | the AR repository with its cleanup policies (replaces `deploy/artifact-registry-cleanup.json`, which is deleted) |
| `cluster.tf` | the Autopilot cluster (decision 3) |
| `secrets.tf` | 3 secret objects + 3 `secretAccessor` members (decision 5) |
| `network.tf` | the global IP, `data "google_dns_managed_zone"` `avivops-com`, the A record |
| `monitoring.tf` | the 3 alert policies from the JSON files (decision 6) |
| `imports.tf` | the 20 `import` blocks; **removed after the apply** (as M12 decision 10: kept, they'd break a rebuild plan) |
| `.terraform.lock.hcl` | hashes for `darwin_arm64` + `linux_amd64` |

Names that are fixed facts (`avivops`, `avivops-ip`, `avivops-com`, the secret names) are literals in the code, not variables: one place to read them, and M15/M16's cross-layer test (D21) can match them as text. No outputs (nothing consumes them yet; M14 doesn't need any). *Alternative:* one `main.tf` (fewer files; 02 §3 already chose one file per area).

### Decision 2 — Who runs what against GCP
| Step | Who | Writes anything? |
|---|---|---|
| `terraform init -backend=false`, `providers lock`, `fmt`, `validate` | me | no (no GCP call; the provider download only) |
| **First `terraform init`** with the `gcs` backend | **you** | **expected: yes, an empty state object** `production/default.tfstate` (Terraform's GCS backend writes an empty state for the default workspace when none exists). Free, a few hundred bytes |
| The cluster draft `terraform plan -generate-config-out=…` (decision 3) | **you** | no (a plan; the lock object comes and goes) |
| **Iteration plans** while trimming the cluster and checking the other 18: `terraform plan -lock=false` (no `-out`, never `apply`) | **me**, with your ADC, as in M12.6 | no: read-only, free |
| The reviewed `terraform plan -out=production.tfplan` and the `terraform apply production.tfplan` | **you** | the apply writes state only (imports) |

**Recommendation: as in the table.** Your approval of this plan approves exactly my read-only `plan -lock=false` runs in `infra/production/`; anything else against GCP I ask first. *Alternative:* you run every iteration plan and I read its output (more round trips; the cluster may need several).

### Decision 3 — The cluster (the riskiest import)
- **Draft:** an `import` block for the cluster and **no** resource block; you run `terraform plan -generate-config-out=generated_cluster.tf`. Terraform writes every argument it read. I move that file to the scratchpad (not committed; it is long and contains things we don't manage) and write `cluster.tf` from it.
- **Trimmed to what we mean to manage** (everything else is left to GKE and stays out of the code: Autopilot's computed settings like node pools, add-ons, autoscaling, logging/monitoring components, IP ranges, datapath):
  ```hcl
  name, location = "us-central1", project
  enable_autopilot = true
  network = "default", subnetwork = "default"          # as GKE reports them (exact form from the draft)
  release_channel { channel = "REGULAR" }
  secret_manager_config { enabled = true }
  deletion_protection = true                           # Terraform-only; the importer sets it true (S2)
  lifecycle { prevent_destroy = true }
  ```
  Kept beyond this list only if the plan proves a field is needed to avoid a diff or a replacement (e.g. a `ForceNew` argument that isn't `Computed`), each one named in the implementation notes.
- **Bar:** the cluster shows *will be imported* with **no attribute change and no replacement**. **No `ignore_changes`** unless a field turns out to be server-managed and flapping; if so, I stop, list it, and ask (with the alternative of managing it explicitly).
- *Alternative:* write the block by hand from M11's inventory and iterate. Same end state; the draft shows us every argument the provider reads, which is safer for an import.

### Decision 4 — Guards (D17)
- `deletion_protection = true` on the cluster; **`lifecycle { prevent_destroy = true }` on the cluster, the IP, the A record, the 3 secrets and the AR repository** (7 resources). A plan that would destroy or replace one of them fails.
- APIs: `disable_on_destroy = false` (removing a block never disables an API). Alert policies and the secrets' IAM members: no guard (re-creatable from code; a policy re-created gets a new ID, which the runbook lists, so M14's "refuse any delete/replace" check is what protects them).
- **Not used:** the new `deletion_policy = "PREVENT"` and the secrets' `deletion_protection = true`. They would protect even when a block is *removed* from the code (where `prevent_destroy` disappears with the block), but they're Terraform-only fields that the importer may leave at their defaults, so the first plan could show them as in-place "changes" (state only, no API call) and spoil the *0 to change* bar. M14's no-delete check covers removed blocks. *Alternative:* add them after the import, in a later PR (one in-place, state-only change per resource).

### Decision 5 — Secrets (D18)
- **Objects only:** `replication { auto {} }`. *(As built, M13.3, your choice A:* **no `labels` argument**: declaring `app = "avivops"` planned an in-place update on each secret, see the M13.3 notes; the label stays on the secrets, unmanaged.) **No `google_secret_manager_secret_version`, no data source that reads a version**: no value ever enters state.
- IAM: three `google_secret_manager_secret_iam_member`, `roles/secretmanager.secretAccessor`, member `principal://iam.googleapis.com/projects/${var.project_number}/locations/global/workloadIdentityPools/${var.project_id}.svc.id.goog/subject/ns/avivops/sa/avivops`. Non-authoritative, as everywhere.
- One resource with `for_each` over the three names (and one IAM member resource the same way). *Alternative:* three explicit blocks each (clearer diffs, 3× the text).

### Decision 6 — Alert policies from the JSON files (D24, P5)
- `monitoring.tf` reads `deploy/monitoring/alert-*.json` with `fileset` + `jsondecode(file(…))` and maps them with `dynamic` blocks onto **one** `google_monitoring_alert_policy` with `for_each`, keyed by the file name (`error-logged`, `container-restarts`, `left-running`). Mapped fields (exactly those the three files use): `displayName`, `combiner`, `enabled`, `severity`, `documentation.{content, mimeType}`, `conditions[].displayName`, `conditionThreshold.{filter, aggregations[].{alignmentPeriod, perSeriesAligner, crossSeriesReducer}, comparison, thresholdValue, duration, trigger.count, evaluationMissingData}`, `conditionMatchedLog.filter`, `alertStrategy.{autoClose, notificationRateLimit.period}`.
- **`thresholdValue` omitted = 0** (`try(…, 0)`): the API's omission and the file's explicit `0` both mean 0, so either form plans clean.
- `notification_channels = [var.notification_channel]`: the channel's **ID** only, from `terraform.tfvars`; the JSON files stay channel-free (their existing tests check that).
- **A new test** fails if a JSON file uses a key the mapping doesn't carry: otherwise adding e.g. `userLabels` to a file would silently not reach GCP.
- Imported by their IDs (P11–P13). The phase-1 tests on the JSON files keep working unchanged.
- **The trial P5 asked for** is the iteration plan (decision 2): the three policies must import with no change. If the mapping can't get there cleanly, the fallback is HCL with the JSON tests rewritten; I'd stop and ask before switching.

### Decision 7 — The AR repository and its cleanup policies (D24)
- `location = var.region`, `repository_id = "avivops"`, `format = "DOCKER"`, `mode = "STANDARD_REPOSITORY"`, `description = "AvivOps service images"`, `cleanup_policy_dry_run = false`, and the two `cleanup_policies` blocks with the **API's own values**: `DELETE` / `tag_state = "ANY"` / `older_than = "2592000s"` (with a `# 30 days` comment) and `KEEP` / `most_recent_versions { keep_count = 10 }`. The provider would also accept `"30d"` (S2), but the live form needs no reliance on a diff-suppress for an import.
- `deploy/artifact-registry-cleanup.json` is **deleted**; `deploy/k8s/README.md` (line 83) points to `infra/production/registry.tf` instead. Phase 1's docs keep their history unchanged.
- The two repository-level IAM members stay in bootstrap (06 decision 3); nothing IAM in `registry.tf`.

### Decision 8 — IP and DNS
- `google_compute_global_address` `avivops-ip`: `address_type = "EXTERNAL"`, `ip_version = "IPV4"` (written explicitly although they're the defaults), no description, no labels. The address itself is read, never set.
- The zone is a **data source** (P-5 stays manual: DNSSEC, the registration's name servers). The A record: `name = "api.${data.google_dns_managed_zone.avivops.dns_name}"`, `type = "A"`, `ttl = 300`, `rrdatas = [google_compute_global_address.avivops.address]`.

### Decision 9 — Policy tests for production (M13 extends `test_infra_policy.py`)
Shared checks run on **both roots** (parametrized): Terraform/provider pinned exactly; lock file for both platforms; `gcs` backend with the right prefix (`bootstrap` / `production`); no `_iam_policy`/`_iam_binding`, no service-account keys, **no `google_secret_manager_secret_version`**. Production only, the essentials:
- `deletion_protection = true` on the cluster; `prevent_destroy` on the cluster, IP, A record, secrets and AR repository;
- the APIs: exactly the 7, `disable_on_destroy = false`;
- secret IAM: only `secretAccessor`, only to the KSA principal;
- alert policies: read from `deploy/monitoring/` with `jsondecode`, the channel only from `var.notification_channel`, and the "every JSON key is mapped" test (decision 6);
- `terraform.tfvars`: the channel is a channel **ID** (`projects/aviv-517610/notificationChannels/<digits>`), nothing else about it;
- the existing "no `@`" test already scans all of `infra/` (it covers production automatically);
- `deploy/artifact-registry-cleanup.json` no longer exists.

Not tested offline (the plan proves it): the cluster's trimmed arguments, the cleanup policy values.

---

## Expected first plan (M13.5)
**20 to import, 0 to add, 0 to change, 0 to destroy.**
- Import (20): 7 APIs; AR `avivops`; the cluster; 3 secrets; 3 `secretAccessor` members; `avivops-ip`; the `api` A record; 3 alert policies.
- Read: the DNS zone (data source; not counted).
- **Any change on an imported resource stops us**: we fix the code, never the live resource, and re-plan. An in-place change is only acceptable if it's listed and approved by you first; none is expected.
- Read with `terraform show -json production.tfplan`: every resource change must be `no-op` with `importing` set, and no `update`, `create`, `delete`, replace or deferred action (as in M12.4).

## Subtasks (in order)

| # | Who | Subtask | Output | Depends on |
|---|---|---|---|---|
| **M13.0** | me | Commit this plan (with your decisions recorded). | this file | your approval |
| **M13.1** | me | `infra/production/` skeleton: `versions.tf`, `backend.tf`, `providers.tf`, `variables.tf`, `terraform.tfvars`; `apis.tf`, `registry.tf` (JSON deleted, k8s README pointer), `network.tf`; their imports in `imports.tf` (7 APIs, AR, IP, A record). `terraform init -backend=false`, `providers lock` (both platforms), `fmt -check`, `validate`. | code, lock file | M13.0 |
| **M13.2** | me | `secrets.tf` (3 + 3 IAM members) and `monitoring.tf` (jsondecode mapping); their imports (6 + 3). The cluster's import block only (no resource block yet). `fmt`, `validate` (expected to fail only on the missing cluster resource, which `-generate-config-out` needs). | code | M13.1 |
| **M13.3** | **you**, then me | (1) **You:** `terraform init` (the backend; creates the empty `production` state), then `terraform plan -generate-config-out=generated_cluster.tf`. (2) **Me:** move the draft to the scratchpad, write the trimmed `cluster.tf` (decision 3), then read-only `terraform plan -lock=false` until all **20 import with zero attribute differences**. Each argument kept beyond decision 3's list is named in the notes. | `cluster.tf` | M13.2 |
| **M13.4** | me | Policy tests (decision 9); mutation check (each guard removed → a test fails). | tests | M13.3 |
| **M13.5** | **you**, guided | `terraform plan -out=production.tfplan` → we read it together (`show -json`: 20 `no-op` imports) → `terraform apply production.tfplan` → `terraform plan` = **No changes**. Then I verify read-only: state in `gs://aviv-517610-tfstate/production/` (20 resources + the data source); cluster `createTime`, IP `34.117.122.90`, certificate expiry, the three policy IDs and channel attachment unchanged; the workload still paused. | live state | M13.4 |
| **M13.6** | me | Remove `imports.tf` (read-only `plan -lock=false` still empty, by me); `infra/README.md` (production section, how to plan/apply it locally until M14); 01 (production resources now Terraform's), 04 N-3 ✅; 03 M13 ✅ as built; README status and table; PR-readiness (pytest, ruff, `fmt`, `validate` both roots, the personal-data grep); push; one PR; the M14 hand-off prompt. | docs, PR | M13.5 |

After each subtask: `uv run pytest`, `uv run ruff check .`, one commit, a short report, then I wait for your "continue". **Order note:** as with bootstrap, the apply (M13.5) happens from this branch before the merge, so the PR contains exactly what was applied. Until M14 wires CI, production changes are planned and applied locally by you.

## Acceptance criteria
- First plan = 20 import, 0 add, 0 change, 0 destroy (all imports with zero attribute differences); after the apply, `terraform plan` = no changes; after `imports.tf` is removed, still no changes.
- State in `gs://aviv-517610-tfstate/production/`; bootstrap's state untouched.
- The cluster's `createTime` (2026-12-14T13:27:41Z), the IP `34.117.122.90`, the certificate (`ACTIVE`, 2027-01-28) and the three alert-policy IDs unchanged; the workload still paused.
- Guards in code: `deletion_protection = true` on the cluster; `prevent_destroy` on cluster, IP, A record, 3 secrets, AR repository. No secret version anywhere.
- `deploy/artifact-registry-cleanup.json` gone; the alert JSON files unchanged and still tested.
- No secret value, email address or channel detail (beyond its ID) in code, tfvars, plans recorded in docs, or docs; all tests and `ruff` green.

## Cost
Nothing billable: imports and plans are API reads; the state is a ~50 KB object. The workload stays paused (the static IP's ≈ $0.24/day runs anyway).

## Risks
- **The cluster import shows a change or a replacement:** the draft-and-trim loop (decision 3) runs read-only before your reviewed plan; `deletion_protection` + `prevent_destroy` make a replacement fail the plan rather than happen; we never apply a plan with a change we haven't listed and agreed.
- **A Terraform-only field shows as an in-place change** (e.g. `deletion_protection`): checked in the provider source (the importer sets it `true`); if anything similar appears, it's state-only, and I list it for your decision.
- **The alert-policy mapping drifts from the JSON** (a key added to a file but not mapped): the new key-coverage test.
- **Apply partly fails:** only state is written; re-running the same plan or a fresh one converges; `terraform state rm` can drop an import without touching the resource.
- **A plan prints something it shouldn't:** the channel is referenced by ID only and never read; no secret values exist in this code; plans aren't committed, only summarised.

## Out of scope
Any workflow or CI change, `terraform` in CI, the planner's/`github-terraform`'s first use (M14); the Helm chart (M15); changing any resource (R5–R7 are M17's); the bootstrap root (unchanged); 5b and the E2E `restore` gap (06, carried forward); the certificate-renewal window (from 2026-12-29).

---

## Implementation notes

### M13.1–M13.2: code (me, 2026-12-20)
- M13.1 `b23005b`: the skeleton (versions, `gcs` backend prefix `production`, providers, variables with a channel-ID validation, `terraform.tfvars`), the 7 APIs (one local set shared by the resource and its import), the AR repository with its cleanup policies (`deploy/artifact-registry-cleanup.json` deleted, `deploy/k8s/README.md` pointer updated), the IP, the zone data source and the A record; 10 import blocks. Lock file identical to bootstrap's.
- M13.2 `50b075a`: the 3 secrets and their `secretAccessor` members, the 3 alert policies from the JSON files (keys and decoded values checked with `terraform console`), 9 more imports and the cluster's import block. `validate` passed even with the cluster import and no resource block (the plan expected a failure there; nothing depended on it).

### M13.3: the cluster draft and the first plans (you + me, 2026-12-20)
- **You:** `terraform init` (the `gcs` backend, `hashicorp/google v8.12.0`), then `terraform plan -generate-config-out=generated_cluster.tf`: the draft was written; the plan ended with the expected *Conflicting configuration arguments* errors in the draft (`enable_autopilot`, `cluster_ipv4_cidr`, `auto_provisioning_defaults.0.disk_size`) and showed the 3 secret label updates below.
- **Me:** the 429-line draft moved to the scratchpad (not committed). `cluster.tf` holds only decision 3's set (name, location, `enable_autopilot`, network and subnetwork in the full form the draft used, `REGULAR`, `secret_manager_config`, `deletion_protection = true`, `prevent_destroy`). **No further argument was needed and no `ignore_changes`.**
- **Count corrected: 20, not 19.** P1–P13 are 13 resources (AR, cluster, 3 secrets, 3 IAM members, IP, A record, 3 policies); M11 wrote "12" and 06/07 carried it. Your first plan showed 19 because the draft's errors left the cluster out. Corrected here, in 05/06 (marked) and the README.
- **The secrets' `labels`:** with `labels = { app = "avivops" }`, each secret planned an in-place update of `labels` and `terraform_labels` (`+ app = avivops`) although `effective_labels` already had it: an import leaves `labels` empty in state, because labels are non-authoritative and only what's in the config is tracked. Applying it would have been a real Secret Manager update per secret (same label, new update time/etag). Without the argument: no change. **Your decision (option A): leave `labels` out**; the label stays on the secrets, unmanaged; managing it later is a small PR that shows that one-time update. (05's note that leaving it out "would not show a change" holds; the reverse, declaring it, does.)
- **Read-only plan afterwards (me, `-lock=false`):** **20 to import, 0 to add, 0 to change, 0 to destroy.** From `terraform show -json`: all 20 `no-op` with `importing`, **zero attribute differences** on each (cluster included), no replace paths, no deferred changes, no drift. The JSON mapping is therefore confirmed for all three policies (P5's trial): no HCL fallback.

### M13.4: policy tests (me, 2026-12-20)
- `tests/avivops/test_infra_policy.py`: helpers take the root; the version pin, lock-file, backend-prefix and forbidden-type tests run on **both roots** (the forbidden types now also reject a secret-version data source). Production tests: `deletion_protection` and Autopilot on the cluster; `prevent_destroy` on cluster, IP, A record, secrets, AR repository; exactly the 7 APIs with `disable_on_destroy = false`; secret IAM only `secretAccessor` to the KSA principal (the string checked); alert policies from `deploy/monitoring/alert-*.json` via `fileset` + `jsondecode`; **every key in the JSON files is read by `monitoring.tf`** (derived from the mapping's `.value.…` chains, so it needs no second list); the channel only from `var.notification_channel`, no concrete channel ID in any `.tf`, and the tfvars line a channel ID; the cleanup JSON gone and the two cleanup policies in Terraform.
- 17 → 33 tests in the file. **Mutation check** on a scratch copy: 18 mutations (each guard off, an API removed, `disable_on_destroy = true`, another role, another KSA, a secret version, a literal channel ID, an unmapped field, wrong prefix, provider version, an `@` in tfvars, a new `userLabels` key in a JSON file, the cleanup JSON back): **each fails a test**. (One first run hit a comment line instead of the code; re-run on the code: caught.)

### M13.5: the import (you, guided; 2026-12-21)
| Step | Who | Result |
|---|---|---|
| 1 | you | `terraform plan -out=production.tfplan` |
| 2 | me | `terraform show -json`: Terraform 1.17.3, complete, applyable, no errors; **20 resource changes, all `no-op` with `importing`**, each with its 05 import ID, **zero attribute differences**, no unknown values, replace paths, deferred changes, drift or output changes; the zone read as a data source. Values checked: cluster `deletion_protection = true`, Autopilot, `REGULAR`; IP `34.117.122.90`; each policy on the one channel ID; the secrets' `effective_labels` `app: avivops`. The bucket's `production/default.tfstate` was still your `init`'s empty state (181 bytes, serial 1, 0 resources) |
| 3 | you | `terraform apply production.tfplan` → *Apply complete! Resources: 20 imported, 0 added, 0 changed, 0 destroyed.* |
| 4 | you | `terraform plan` → **No changes. Your infrastructure matches the configuration.** `production.tfplan` deleted |

**Read-only verification afterwards (me, 2026-12-21):**
- State: `gs://aviv-517610-tfstate/production/default.tfstate` (53,151 bytes, serial 2): **20 managed instances + the zone data source**, Terraform 1.17.3; no lock object left. Bootstrap's state untouched (serial 28, 37 instances, last written 2026-12-19).
- **Nothing in GCP was written by the apply:** the cluster's `createTime` 2026-12-14T13:27:41Z (`RUNNING`, Autopilot, `REGULAR`, Secret Manager add-on, `1.36.6-gke.1146000`); `avivops-ip` `34.117.122.90` `RESERVED`; the A record `300`/`34.117.122.90`; the certificate `ACTIVE`, expiry 2027-01-28; the three policies enabled, one channel each, **last mutated 2026-12-15** (M10.3); the secrets' etags equal to M13's first re-read, label `app=avivops`, only `secretAccessor`; the AR repository last updated 2026-12-20T08:14Z (M12.5's push).
- Workload `paused` (replicas 0, no Ingress, image `8aa2ba4769c3`); no forwarding rules.
- Cost: nothing billable.

### M13.6: docs and PR (me, 2026-12-21)
- `infra/production/imports.tf` removed; a read-only `terraform plan -lock=false -detailed-exitcode` (me) afterwards: **No changes** (exit code 0).
- [`infra/README.md`](../../../infra/README.md): production's contents and guards, how to change it locally until M14, the accepted limits (the unmanaged label; `prevent_destroy` and removed blocks). 01 (production rows now Terraform's; the secrets' label), 04 N-3 ✅, 03 M13 ✅ as built, README status and table.
- PR-readiness: pytest, `ruff check .`, `terraform fmt -check` + `validate` in both roots, the personal-data grep on the branch's diff.

### Carried forward from M13
- **M14:** CI plans and applies `infra/production` (D20): `github-planner` (plan on PRs, `-lock=false`) and `github-terraform` (apply on merge) authenticate for the first time; their roles are untested until then (a missing one fails closed; a one-line bootstrap PR). The planner needs to read everything production refreshes: the APIs, AR, the cluster, secrets and their IAM, the IP, the zone and record, the alert policies (06 decision 7 lists a role for each). `infra.yml`'s apply must refuse any delete or replace (covers removed blocks, which `prevent_destroy` doesn't). `fmt`/`validate` for both roots. The `testIamPermissions` proof that the planner can't read secret values (06 decision 13).
- **Not managed, by choice:** the secrets' label `app: avivops` (M13.3); possibly a small PR later (M17's representative changes are a natural place).
- **Until M14 merges:** production changes are planned and applied locally by you ([`infra/README.md`](../../../infra/README.md)).
- **5b** (node SA `roles/editor`) and the E2E `restore` gap (06): outside Phase 2.
- From 2026-12-29: certificate renewal live window (before 2027-01-28); before 2027-03-15: renew the E2E token.

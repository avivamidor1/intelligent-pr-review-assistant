# 06 — M12 plan (Step B): Terraform bootstrap

> Written 2026-12-19 · **Status: done 2026-12-20 (M12.0–M12.6).** M12.0 committed 2026-12-19; amended by M12.0b the same day. After review you asked for three points to be investigated (the Compute Engine default SA's access to the state bucket; a repository-level Artifact Registry grant; the E2E cost and the return to paused), and approved the four resulting adjustments 5a, 5b, 7 and 12 (marked *Adjusted 2026-12-19*). Then, after a "solo-project, avoid over-engineering" review, you **approved trims** (marked *Trimmed 2026-12-19, M12.0b*): 5a withdrawn (accepted risk); the custom DNS and AR roles replaced by predefined roles (AR still on the repository only); CI plans **production only** (D20 amended), so the planner's roles shrink from 12 to 8; the `workflow_ref` caller clause and the bucket lifecycle rule dropped; the policy tests limited to the essentials. Nothing below is built yet; no Terraform has been applied and nothing in GCP has changed.
> Branch: `avivops/m12-terraform-bootstrap` (from `main` at `8aa2ba4`).
> **M12 changes live identities.** The existing pool `github`, provider `github-actions` and `github-deployer` with its three bindings are imported **with no change**; everything else is new. The apply is yours, from your laptop (P3, D15, 04 N-2).

## Goal
Terraform gets a remote state, and CI gets the identities M13–M14 need, from code in `infra/bootstrap/`:
- the state bucket (D16);
- the APIs that CI authentication and the bootstrap itself depend on;
- the existing WIF pool `github`, provider `github-actions` and `github-deployer` with its three bindings, **imported unchanged** (B1–B6 in [05](05-m11-plan.md#import-ids-28));
- two new identities, `github-planner` and `github-terraform` (D19), each with its own pool and provider, and their roles.

Acceptance (roadmap M12): the plan after the apply is empty; the state is in the bucket; the bucket is private and versioned; no user-managed keys on any service account; a manual deploy run passes with the imported `github-deployer`.

## Starting point (checked 2026-12-19, read-only and free)
- `main` = `origin/main` = `8aa2ba4`; working tree clean; branch created.
- Terraform 1.17.3 and Helm 4.3.3 installed and pinned (M11.1). No `infra/` folder yet.
- **No Application Default Credentials on the laptop** (`~/.config/gcloud/application_default_credentials.json` doesn't exist; only its existence was checked). `gcloud` has project `aviv-517610` and **no `billing/quota_project`** set.
- Repository `avivamidor1/intelligent-pr-review-assistant` (ID `1451926991`), created **2026-11-09**: after GitHub's 2026-07-15 switch, so its OIDC `sub` uses the immutable format (`repo:OWNER@ID/REPO@ID:…`). Nothing here conditions on `sub`, and the longest subject we'd produce (≈ 95 characters) stays under Google's 127-byte limit.
- `deploy.yml` already calls `ci.yml` as a reusable workflow; `e2e.yml` runs after **every** successful `deploy` run (see decision 12).
- Predefined role contents were read with `gcloud iam roles describe roles/<role>` (public role definitions; nothing in the project read or changed).

## How the decisions were checked (2026-12-19)
Google's pages now redirect from `cloud.google.com` to `docs.cloud.google.com` (same content). Pages show no "last updated" date.

| # | Source | Used for |
|---|---|---|
| S1 | docs.cloud.google.com/iam/docs/best-practices-for-using-workload-identity-federation | one provider per pool; attribute conditions |
| S2 | docs.cloud.google.com/iam/docs/workload-identity-federation | pools per environment; 50 custom attributes; `google.subject` ≤ 127 characters |
| S3 | docs.cloud.google.com/iam/docs/principal-identifiers | `principalSet` forms (pool-level, no provider segment) |
| S4 | docs.cloud.google.com/iam/docs/manage-workload-identity-pools-providers | soft delete, undelete, ID reuse, ID format |
| S5 | docs.cloud.google.com/iam/quotas | mapped subject 127 bytes, mapped attributes 8,192 bytes, 50 custom mappings |
| S6 | docs.cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines (GitHub) | required condition, `*_id` claims, APIs to enable |
| S7 | docs.github.com/en/actions/reference/security/oidc; …/oidc-with-reusable-workflows | `job_workflow_ref`, `environment` and `sub` claims; immutable `sub` |
| S8 | github.com/google-github-actions/auth (README, docs/SECURITY_CONSIDERATIONS.md) | "map any claims … before you can assert on" them; ID-based conditions |
| S9 | docs.cloud.google.com/docs/quotas/set-quota-project; …/docs/authentication/troubleshoot-adc | quota project of ADC user credentials and of service accounts |
| S10 | docs.cloud.google.com/iam/docs/roles-overview; …/secret-manager/docs/access-control | basic roles in production; who holds `secretmanager.versions.access` |
| S11 | developer.hashicorp.com/terraform/language/backend/gcs; docs.cloud.google.com/docs/terraform/resource-management/store-state | GCS backend, locking, versioning, migration |
| S12 | docs.cloud.google.com/storage/docs/{buckets, soft-delete, object-versioning, public-access-prevention, uniform-bucket-level-access} | bucket naming, soft delete, versioning costs |
| S13 | developer.hashicorp.com/terraform/language/{files/dependency-lock, providers/requirements}; …/cli/commands/init | lock file, version constraints, `-migrate-state` |
| S14 | `hashicorp/terraform-provider-google` `website/docs` at tag **v8.12.0**: `iam_workload_identity_pool(_provider)`, `storage_bucket`, `google_project_service`, `google_project_iam`, `google_project_iam_custom_role`, `google_service_account(_iam)`, `artifact_registry_repository_iam`, `guides/provider_reference` | resource arguments, soft-delete notes, import formats |
| S15 | `gcloud iam roles describe roles/<role>` for 30 predefined roles (incl. `owner`, `editor`, every `artifactregistry.*` role considered); `gcloud iam list-grantable-roles` on the `avivops` repository | exact permissions per role (decisions 5, 7); which roles can be granted on the repository |
| S16 | docs.cloud.google.com/storage/docs/access-control/{iam, iam-roles} | convenience values and the legacy roles a new bucket grants to basic-role holders |
| S17 | docs.cloud.google.com/artifact-registry/docs/access-control | roles granted on the project or on a repository |
| S18 | docs.cloud.google.com/compute/docs/access/service-accounts; …/kubernetes-engine/docs/how-to/hardening-your-cluster | access scopes and IAM must both allow a call; least-privilege node SA |
| S19 | the M11 raw inventory (`cluster.yaml`, local), `e2e.yml`, `deploy/workload.sh`, `deploy/deploy.sh`, `deploy/monitoring/alert-left-running.json`, [Phase 1 M9 plan](../phase-1/13-m9-plan.md) | node scopes; E2E restore logic; measured E2E costs |

---

## Decisions (for your approval, one by one)

### Decision 1 — WIF trust design (05 Q1)

**What was verified:**
| Claim | Finding | Source |
|---|---|---|
| A `principalSet` is scoped to the pool, not the provider | **Yes, by construction.** Every workload-pool `principalSet` form is `…/workloadIdentityPools/POOL_ID/{*, attribute.NAME/VALUE, group/…, subject/…}`: there is no provider segment, so it can't tell which provider admitted the token. No page says it in one sentence; the identifier format and S1's warning (next row) together establish it. | S3, S1 |
| Google's guidance on several providers in one pool | *"Use a single provider per workload identity pool to avoid subject collisions."* And: if you federate with several providers, *"create multiple workload identity pools"*. S2 also recommends a pool per environment. | S1, S2 |
| Pool / provider limits | **Pools per project and providers per pool: not stated** on S2/S4/S5 (S5's 200 providers per pool is for *workforce* pools, a different product). Stated: `google.subject` ≤ **127 bytes**; mapped attributes ≤ **8,192 bytes** in total; ≤ **50** custom attributes; IDs 4–32 characters `[a-z0-9-]`, not starting `gcp-`; display name ≤ 32 characters. We'd have 3 pools of ours (+ 3 Google-managed) with 1 provider each. | S2, S4, S5 |
| 30-day soft delete | Deleting a pool deletes its providers and its identities **lose access**; a pool or provider can be **undeleted for 30 days**; **its ID can't be reused until it's permanently deleted**. While a pool is deleted, existing tokens stop working; if undeleted, they work again. Whether a soft-deleted pool counts toward a limit: not stated. Google suggests **disabling** instead of deleting. | S4, S14 |
| `job_workflow_ref` for a reusable workflow | In a job of a reusable workflow, **`job_workflow_ref` is the called workflow**, `OWNER/REPO/.github/workflows/infra.yml@refs/heads/main`; *"the `workflow`, `ref`, and other attributes describe the caller workflow"*. `environment` is the called job's environment, and `sub` then is `repo:…:environment:production` (no `job_workflow_ref` in the default `sub`). | S7 |
| Mapping it | Any claim can be mapped; Google and the auth action both say to **map a claim before asserting on it**: `attribute.job_workflow_ref = assertion.job_workflow_ref`, then `assertion.job_workflow_ref == '…'` in the condition. Google gives no `job_workflow_ref` example of its own. | S6, S8 |
| Not explicit in the docs | That `workflow_ref` is the **caller** in a reusable workflow (S7 says the caller's "`workflow`, `ref`, and other attributes", and its example token has no `workflow_ref`). It matters for the consequence below; nothing in the new conditions relies on it any more (M12.0b). | S7 |

**Consequence for today's provider (important, already true):** when `deploy.yml` calls a reusable `infra.yml` (M14), that job's token has `workflow_ref = …/deploy.yml@refs/heads/main`, `ref = refs/heads/main` and `environment = production`, so **`github-actions`' existing condition admits it**, and through the pool-wide binding it could impersonate `github-deployer`. That isn't an escalation (`deploy.yml` can already do that) but it shows why a new provider must not join pool `github`: anything it admits gets `github-deployer`.

**Options:**
| | Design | For | Against |
|---|---|---|---|
| **A** | **Three pools, one provider each:** `github` (unchanged: `github-actions` → `github-deployer`), `github-terraform` (→ `github-terraform`), `github-planner` (→ `github-planner`) | Google's stated best practice (S1); the live pool/provider/binding import with no change; a mistake in one provider's condition can't reach another identity; easy to test offline | 2 more pools; their IDs are locked for 30 days if ever deleted (prevent_destroy below) |
| B | One pool, three providers; narrow `github-deployer`'s binding to an attribute only `github-actions` maps | One pool | Changes the live provider and binding in M12 (not "import unchanged"); against S1; every future provider must avoid mapping that attribute |
| C | One pool, one provider admitting all three uses; separate them by `principalSet` attributes per SA | One provider | Rewrites the live condition to admit PR tokens; `github-deployer`'s safety then rests on its binding alone; attribute values like `job_workflow_ref` contain `/` and `@`, awkward in a `principalSet` path |
| D | Direct resource access (`principal://` in resource IAM, no service accounts) | Google's preferred model for new setups | Rebuilds Phase 1's working auth; out of Phase 2's scope |

**Recommendation: A**, with:
- **Pool `github-terraform`**, provider `github-terraform` (display names `GitHub Actions: Terraform apply`, 30 characters). Mapping (only what the condition uses, plus the subject): `google.subject = assertion.sub`, `attribute.repository_id`, `attribute.ref`, `attribute.environment`, `attribute.job_workflow_ref`. Condition:
  ```
  assertion.repository_id == '1451926991' && assertion.ref == 'refs/heads/main' && assertion.environment == 'production' && assertion.job_workflow_ref == 'avivamidor1/intelligent-pr-review-assistant/.github/workflows/infra.yml@refs/heads/main'
  ```
  *Trimmed 2026-12-19 (M12.0b):* the earlier extra clause `assertion.workflow_ref.startsWith('…/deploy.yml@')` (only `deploy.yml` may call `infra.yml` to apply) is dropped. It relied on the not-explicit "caller" semantics, and `job_workflow_ref` + `main` + the `production` environment already pin the identity to one reviewed workflow on `main`; only you write workflows.
- **Pool `github-planner`**, provider `github-planner` (`GitHub Actions: Terraform plan`, 29). Mapping: `google.subject`, `attribute.repository_id`, `attribute.job_workflow_ref`. Condition: repository ID **and** `assertion.job_workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/infra.yml@')`, any ref (PR branches, the weekly drift run). Fork PRs and Dependabot are M14's to confirm (not stated in S7).
- **Bindings:** each new SA's `roles/iam.workloadIdentityUser` → `principalSet://…/workloadIdentityPools/<its pool>/attribute.repository_id/1451926991`, the same shape as `github-deployer`'s; the provider's condition does the narrowing, as today.
- **Guards:** `prevent_destroy` on all three pools and providers (a deleted `github` would stop Phase 1 deploys, and its ID would be blocked for 30 days). An offline test enforces: one provider per pool; each SA's `workloadIdentityUser` member names its own pool, and only that one; the imported provider's mapping and condition equal 05's text character for character.

### Decision 2 — `cloudresourcemanager.googleapis.com` (05 Q2)

**What was verified:**
- Project IAM is read and written through the Resource Manager API (`resourcemanager.projects.getIamPolicy/setIamPolicy`), which `google_project_iam_member` uses (S14). Bootstrap has project-level members (B5 + the new roles), so its plan reads them. (Since M12.0b only you plan bootstrap, locally; CI plans production only. Google still lists the API among those WIF pipelines need (S6), so it stays enabled for CI too.)
- **Quota project:** ADC user credentials get the current `gcloud` project (`aviv-517610`) as their quota project by default, and *"the API … must be enabled in whatever project you specify"* (S9). For a service account, including by impersonation, *"the project associated with the service account is used"* (S9), again `aviv-517610`. So **both the laptop and CI need it enabled in `aviv-517610`.**
- Google's WIF-for-pipelines page lists it among the APIs to enable: *IAM, Resource Manager, Service Account Credentials, Security Token Service* (S6).
- Why M11's `gcloud projects get-iam-policy` worked without it: `gcloud` with user credentials and no `billing/quota_project` bills its own client project (consistent with S9; `billing/quota_project` is unset here).

**Options:** (a) **you enable it once with `gcloud services enable cloudresourcemanager.googleapis.com` before the first plan, and bootstrap imports it** (adopt, like the other APIs); (b) Terraform creates it with a first `apply -target` (the first plan's refresh of the imported B5 already needs the API, so this takes two applies and a `-target`, which Terraform reserves for exceptions); (c) don't enable it and point `billing_project` elsewhere (no other project exists, and it doesn't help CI).

**Recommendation: (a).** Free; recorded in 04 as part of N-2; the import makes it Terraform's afterwards.

### Decision 3 — Which root holds B6, `github-deployer`'s writer binding on the AR repository (05 Q3)

| | Option | For | Against |
|---|---|---|---|
| **a** | **Bootstrap**, naming the repository by its ID string | D15: every grant **to a CI identity** lives where only you apply; `github-terraform` can't widen or move `github-deployer` | Bootstrap depends on a resource production owns: in a rebuild from nothing, the first bootstrap apply fails on B6 until production has created the repository (re-apply bootstrap after production) |
| b | Production, next to the repository | Resource-level IAM stays with its resource | CI's apply identity then holds, in code it applies, the grant over another CI identity (it has `setIamPolicy` on the repository through decision 7's `artifactregistry.admin`, but bootstrap keeps the grant where only you apply) |
| c | Project-level `artifactregistry.writer` in bootstrap | No cross-root dependency | Widens `github-deployer` from one repository to all (a change to a live identity; not "import unchanged") |

**Recommendation: (a)**, and 04 §6's rebuild order gains "re-apply bootstrap after the first production apply". Non-authoritative (`_iam_member`), so the production root's repository resource and this member never fight.

### Decision 4 — APIs per root (05 Q4)

**Recommendation:**
| Root | APIs (`google_project_service`, `disable_on_destroy = false`) | Why |
|---|---|---|
| **Bootstrap (5)** | `iam`, `iamcredentials`, `sts` (from the ten), **`cloudresourcemanager`** (decision 2), **`storage`** (on by default; the bucket needs it) | What CI authentication and the bootstrap itself need: they must exist before production can be planned |
| **Production (7, M13)** | `artifactregistry`, `compute`, `container`, `dns`, `logging`, `monitoring`, `secretmanager` | What the resources in `infra/production` use |
| Not managed | `serviceusage` (Terraform needs it to manage the others; managing it adds nothing), the other 32 defaults | Recorded in 05; unchanged |

All imported (they're on). The import count becomes **30** (28 + `cloudresourcemanager` + `storage`): **11 in bootstrap** (B1–B6 + 5 APIs), 19 in production (12 + 7 APIs) *(corrected in M13.3: 20, 13 + 7; P1–P13 are 13)*.
*Alternative:* all ten in production (one place for APIs; but bootstrap would then depend on production for the APIs its own identities use). `disable_on_destroy = false` means removing a block from code never disables an API (S14). Note: `github-terraform` holds `serviceusage.serviceUsageAdmin` (decision 7), so it could disable any API through reviewed code, wherever the block lives.

### Decision 5 — The state bucket (05 Q5)

**What was verified:** bucket names are global and *publicly visible*; avoid personal data and *"project names, project numbers"* (S12). The project ID is already public in this repository (workflows, docs). The GCS backend locks state and *"highly recommend[s]"* object versioning (S11). Soft delete is **on by default, 7 days, billed** (S12); Google now recommends soft delete over versioning for recovery (S12), but S11/D16 want versioning for state history; both can coexist. In 8.12.0, omitting `soft_delete_policy` keeps the server value (S14). Noncurrent versions cost the same as live ones (S12).

**Recommendation:**
| Setting | Value | Note |
|---|---|---|
| Name | **`aviv-517610-tfstate`** | Says what it is; no new information (project ID public already). *Alternative:* a random suffix (Google's sample) — avoids a squatter taking the name first, but needs the `random` provider and the backend block can't use variables anyway. If the name is taken, the plan fails and we pick another |
| Location / class | **`us-central1`**, `STANDARD` | Same region as everything else; Google's sample uses `US` multi-region (more durability, nothing we need for a ~100 KB file) |
| Access | `uniform_bucket_level_access = true`, `public_access_prevention = "enforced"` | S12 |
| Versioning | `versioning { enabled = true }` | D16, S11 |
| Lifecycle | **none** (*Trimmed 2026-12-19, M12.0b*: the earlier "≥ 30 days noncurrent and ≥ 10 newer versions" rule is dropped) | Noncurrent versions are kept indefinitely: a year of ~100 KB states is a few MB, free in practice. Satisfies D16 ("no deletion before 30 days") trivially |
| Soft delete | **not declared**: the server default (7 days) stays (*Trimmed, M12.0b*) | Omitting the block keeps the server value in 8.12.0 (S14) |
| Guards | `force_destroy = false`, `lifecycle { prevent_destroy = true }` | your instruction, D17 |
| Encryption, labels | Google-managed key; no labels | |
| Bucket IAM (non-authoritative members) | `github-terraform`: `roles/storage.objectAdmin`; `github-planner`: `roles/storage.objectViewer` | Plans run with `-lock=false` (read-only); the bucket-level roles add nothing project-wide. `bucketViewer` dropped (M12.0b): it was only for planning bootstrap in CI |
| Convenience bindings | **left as Google creates them** (*Trimmed, M12.0b*: 5a withdrawn) | below |
| Backend | `bucket = "aviv-517610-tfstate"`, `prefix = "bootstrap"` (production: `"production"`, M13) | |

**5a — the Compute Engine default SA and project Editors (*Adjusted 2026-12-19*, then *withdrawn 2026-12-19, M12.0b*: accepted risk).**
- **Why withdrawn:** the state holds no secret values; the second Editor binding is expected (your confirmation in M11); from a node the default SA could only *read* state; and 5b below shows any Editor can reach `github-terraform` (and so the state) anyway. 5a would be a partial fix, done by hand, with drift Terraform can't see and a lock-out risk. **The risk is accepted and recorded** (here, and in 04/`infra/README.md` in M12.6): project Owners and Editors, including the Compute Engine default SA, can reach the state through the bucket's default convenience bindings. If 5b is ever done, this can be revisited.
- The analysis that led to 5a, kept for the record:
- **How project roles reach a bucket (verified):** `roles/editor` and `roles/owner` contain **no `storage.objects.*` permission** at project level (S15). Basic-role holders reach objects only through **convenience-value bindings in each bucket's own IAM policy**, which Google adds to every new bucket. With uniform access these are `legacyBucketOwner` + `legacyObjectOwner` for Owner and Editor principals (read, write and delete state) and `legacyBucketReader` + `legacyObjectReader` for Viewer principals. Google advises to *"generally avoid using convenience values in production"*, and they can be revoked per bucket (S16).
- **The exposure today:** the Compute Engine default SA (`roles/editor`) and the second user binding (`roles/editor`) would get read/write on state through `projectEditor`. From Autopilot's nodes the SA's token carries only `devstorage.read_only`, `logging.write`, `monitoring`, `servicecontrol`, `service.management.readonly` and `trace.append` (S19), and scopes and IAM must both allow a call (S18): from a node it could **read** state, not write it or call Compute or IAM. Pods run as their KSA through Workload Identity, not as the node SA. The state holds no secret values (D18), and a tampered state can't make an apply do anything outside the reviewed code (an apply converges to the code; tampering shows as errors or unexpected plans).
- **What 5a would have done (not done):** remove the `projectEditor`/`projectViewer` convenience bindings from this bucket only, by hand with four `gcloud storage buckets remove-iam-policy-binding` commands after the apply, keeping `projectOwner` (Owner has no object permissions of its own, so it is how *you* plan and apply). Not expressible in Terraform without an authoritative IAM resource, which this project doesn't use.
- **Also rejected:** a customer-managed KMS key (Cloud Storage decrypts on the reader's behalf, so it doesn't stop a reader with object access); a customer-supplied key (CI would need it as a GitHub secret); IAM deny policies and a separate state project (new mechanisms, outside scope).

**5b — the root cause, and why 5a was withdrawn (carried forward, outside M12; approved 2026-12-19).** Any project **Editor** holds `iam.serviceAccounts.actAs` (S15), so it can start a VM running as `github-terraform` and reach state (and everything else that identity can do). That is a property of `roles/editor` itself: it applies to the second user binding, and to the Compute Engine default SA when used outside a node. The root fix is Google's GKE hardening guidance (S18): replace the default SA's `roles/editor` with `roles/container.defaultNodeServiceAccount` (or a dedicated node SA). It changes the identity Autopilot's nodes run as, so it is **not part of M12** (or Phase 2's scope): recorded under [Carried forward](#carried-forward-from-m12-step-b).

### Decision 6 — Provider pin (05 Q6)

**What was verified:** HashiCorp recommends **`~>`** in root modules (a maximum) and committing the lock file; with a lock entry, `init` *"will always re-select that version"* until `-upgrade` (S13). Registry installs record hashes for all platforms in practice; `terraform providers lock -platform=…` adds them explicitly (S13).

| | Option | For | Against |
|---|---|---|---|
| **a** | **`version = "8.12.0"`** exact + lock file | Matches decision 1 of M11 (Terraform exact); the version is readable in one place; an upgrade is a deliberate PR (constraint + lock) | Deviates from HashiCorp's `~>` advice (written for teams that want routine minor upgrades) |
| b | `~> 8.12.0` + lock file | HashiCorp's style; patch upgrades by `init -upgrade` | The lock file is the real pin either way; two places to look |

**Recommendation: (a)**, with the lock file committed carrying hashes for **`darwin_arm64` and `linux_amd64`** (`terraform providers lock -platform=darwin_arm64 -platform=linux_amd64`), and CI using `-lockfile=readonly` (M14). Same in `infra/production` (M13).

### Decision 7 — The new identities' roles (05 Q7)

**What was verified (S10, S15):**
- `secretmanager.versions.access` (reading values) is in **`roles/owner`, `roles/secretmanager.admin` and `roles/secretmanager.secretAccessor`** only, among the roles considered. **Not** in `roles/viewer`, `roles/editor`, `roles/secretmanager.viewer` (S10 says so explicitly; S15 confirms by listing the permissions), nor in `roles/iam.securityReviewer`. **So D19's planner (`roles/viewer` + `roles/iam.securityReviewer`) can't read secret values.**
- But `roles/viewer` has **6,407 permissions**, including `monitoring.notificationChannels.get` (**the channel's labels hold your email address**: PR code running as the planner could print it into a public log), `iam.serviceAccountKeys.get/list` and all logs. Google: *"In production environments, do not grant basic roles unless there is no alternative"* (S10). `roles/monitoring.viewer` has the same channel permission; `roles/monitoring.alertPolicyViewer` doesn't.
- `roles/secretmanager.admin` includes `versions.access` and `versions.add`: as `github-terraform`'s Secret Manager role it would let the apply identity read every secret value.
- `roles/artifactregistry.repoAdmin` **can't update a repository** (no `repositories.update`). Per role (S15):

  | Role | update | create | setIamPolicy | upload | delete |
  |---|---|---|---|---|---|
  | `admin` | ✓ | ✓ | ✓ | ✓ | ✓ |
  | `editor` | ✓ | ✓ | – | ✓ | ✓ |
  | `repoAdmin`, `createOnPushRepoAdmin`, `writer` | – | – | – | ✓ | – |
  | `reader`, `viewer` | – | – | – | – | – |
- **Artifact Registry roles can be granted on a single repository** (*Adjusted 2026-12-19*): `gcloud iam list-grantable-roles` on `…/repositories/avivops` lists `roles/artifactregistry.admin` and the others (S15); Google: roles can be granted *"on the Google Cloud project or the Artifact Registry repository"* (S17). A repository-level grant can't **create** that repository (the grant only exists once the repository does). Even at repository level, `admin` would let `github-terraform` push images; tags are mutable, so it could replace a deployed tag that the next pod restart pulls.
- `roles/dns.admin` includes `dns.managedZones.delete` (the zone is manual, P-5, with DNSSEC).
- `roles/container.clusterAdmin` (15 permissions) manages clusters but **no Kubernetes objects**: `github-terraform` can't touch the workload.
- Owner does **not** include `iam.serviceAccounts.getAccessToken`: you can't impersonate the new SAs from the laptop without granting yourself Token Creator.

**Recommendation, `github-planner`** (project level unless noted; all read-only). *Trimmed 2026-12-19 (M12.0b):* CI plans **production only** (D20 amended), so the roles that were there only to plan bootstrap are dropped: `roles/iam.securityReviewer`, `roles/iam.workloadIdentityPoolViewer`, `roles/iam.serviceAccountViewer` and the bucket's `roles/storage.bucketViewer`. The production root's only IAM reads are the secrets' policies, which `secretmanager.viewer` covers (`secretmanager.secrets.getIamPolicy`, S15). **7 project roles + 1 bucket role:**
| Role | For |
|---|---|
| `roles/serviceusage.serviceUsageViewer` | `google_project_service` |
| `roles/artifactregistry.reader` | the repository (also lets it pull images: public code anyway) |
| `roles/container.clusterViewer` | the cluster's metadata only (5 permissions) |
| `roles/secretmanager.viewer` | secret metadata and IAM, **no values** |
| `roles/compute.viewer` | the global address |
| `roles/dns.reader` | the zone (data source) and the record |
| `roles/monitoring.alertPolicyViewer` | the alert policies, **not the channel** |
| on the bucket: `roles/storage.objectViewer` | state (both prefixes) |

The planner still gets **no basic role**: `roles/viewer` would expose the notification channel (your email) to PR code, and the narrow list costs seven items, not complexity.

**`github-terraform`** (production root only; never bootstrap). *Trimmed 2026-12-19 (M12.0b):* predefined roles everywhere except Secret Manager; **one** custom role.
| Role | For |
|---|---|
| `roles/serviceusage.serviceUsageAdmin` | the 7 production APIs |
| `roles/artifactregistry.admin`, **granted on the `avivops` repository only**, from bootstrap next to B6 | the repository and its cleanup policies. *Trimmed:* replaces the custom `avivopsRepositoryConfigEditor` (`get`+`update`) of the M12.0 adjustment. Accepted: through reviewed code CI could also push images to, change the IAM of, or delete this one repository (`prevent_destroy` in code); nothing on any other repository. Removes the open question whether `update` alone is enough for cleanup-policy changes |
| `roles/container.clusterAdmin` | the cluster; no in-cluster access |
| `roles/compute.publicIpAdmin` | the global address |
| `roles/monitoring.alertPolicyEditor` | the alert policies |
| `roles/dns.admin` | the A record and the zone data source. *Trimmed:* replaces the custom `avivopsDnsRecordAdmin`. Accepted: CI could delete or change the zone through reviewed code; Terraform only *reads* the zone, and Cloud DNS won't delete a zone that still has records, so the remaining risk is a deliberate, reviewed change |
| **custom `avivopsSecretObjectAdmin`**: `secretmanager.secrets.{create,delete,get,list,update,getIamPolicy,setIamPolicy}` | secret objects and their IAM, **no `versions.*`** (principle 5: CI can't simply read the Anthropic key or the App's private key). Honest limit: with `setIamPolicy` a compromised step could grant itself access and then read; that leaves a visible IAM change instead of a silent read |
| on the bucket: `roles/storage.objectAdmin` | state read/write and the lock object |

Not granted: any project-IAM admin role (D15), `iam.serviceAccounts.actAs` on the Compute Engine default SA, any project-level Artifact Registry role. Consequences: CI **can't create a new cluster** (Autopilot creation needs `actAs` on the node SA) **or a new repository** (the repository-level grant can't create it, and bootstrap's repository-level members need the repository to exist, like B6); a rebuild adds what's needed with a bootstrap PR, or you apply production locally (04 §6). The custom role has its own soft delete (7 days, name blocked up to 37: S14), so it gets `prevent_destroy` too.

*Alternatives:* D19's `roles/viewer` + `securityReviewer` for the planner (2 bindings instead of 8, but the channel email and 6,400 permissions); predefined `secretmanager.admin` for `github-terraform` (no custom role at all, but secret values directly readable by CI); custom roles for DNS and AR too (the M12.0 version: tighter, but more to maintain and an unverified permission set for AR).

**What can't be proven in M12:** that these lists are *sufficient*. Bootstrap's plan runs as you. The planner's first real plan and `github-terraform`'s first (no-op) apply are M14's; write permissions are first exercised by M17's R5–R7. A missing permission fails the job (closed); the fix is a one-line bootstrap PR. **Insufficient is safe; excessive isn't.**

### Further decisions this plan needs

8. **Laptop credentials for Terraform:** `gcloud auth application-default login` (Google's documented path; writes a refresh token to `~/.config/gcloud/`, quota project `aviv-517610`, which is why decision 2 comes first). *Alternative:* `export GOOGLE_OAUTH_ACCESS_TOKEN=$(gcloud auth print-access-token)` per shell (1-hour token, nothing on disk; enough for one plan/apply). **Recommendation: ADC**, since M13.7 also runs locally; `gcloud auth application-default revoke` after M13 is optional.
9. **The backend block arrives after the first apply.** `infra/bootstrap/` is committed without `backend.tf` (local state); after the apply, `backend.tf` (`gcs`, bucket, prefix `bootstrap`) is added and `terraform init -migrate-state` copies the state in (it prompts; answer `yes`) (S11, S13). The local `terraform.tfstate*` is then deleted by you. `.gitignore` gains `.terraform/`, `*.tfstate`, `*.tfstate.*`, `*.tfplan`, `crash.log`; the lock file is committed.
10. **Import blocks are removed after the successful import** (M12.6). Kept, they'd fail a rebuild plan (*cannot import non-existent remote object*); their IDs stay recorded in 05.
11. **Offline checks in M12, CI wiring in M14.** M12 adds `tests/avivops/test_infra_policy.py` (pure pytest on the `.tf` text: no new dependency, runs in today's `lint-test` job), limited to the essentials (*Trimmed, M12.0b*; list in M12.3). `terraform fmt -check`/`validate` run locally in M12 and join CI in M14's `infra` job (it needs `setup-terraform` pinned by SHA and the job design there; `fmt`/`validate` still cover both roots, only `plan` is production-only).
12. **M12.5's manual deploy run is not quite free** (*Adjusted 2026-12-19*, approved). *Actions → deploy → Run workflow* builds `main`'s HEAD (`8aa2ba4`, docs only since `75b5b51`), pushes `:8aa2ba4…`, and `deploy.sh` keeps the paused state (it rolls one pod out for a few minutes to prove the image, then scales back to 0). **`e2e.yml` then runs automatically** (`workflow_run`): resume, two reviews, `restore`. **Recommendation:** let it run. It proves `e2e.yml`'s three WIF logins with the imported identity too. *Alternative:* cancel the E2E run while its `state` job is still running (before the `e2e` job resumes anything): free, but only `deploy.yml` is proven.
    - **Cost (measured, not exact in advance):** Phase 1's last full run from paused took ~9 min of LB + pod ≈ **$0.006** (GCP) and two simple-path reviews ≈ **$0.015** (Anthropic, billed outside the GCP budget) (S19). The deploy's brief pod < $0.001; GitHub runners are free on a public repository; the extra image falls under the existing cleanup policy. **≈ $0.02–0.03 in all.** Actuals: the Anthropic Console's usage, GCP billing a day later.
    - **Return to paused: very likely, not guaranteed.** `restore` runs with `always()` whenever `state` succeeded (also after a failed or cancelled `e2e` job), pauses, then reads the state back and fails unless `paused`. Proven after a real failure and in full runs (M9); the cancel path is documented by GitHub but not observed live. **Gaps:** (i) `pause` attempts both steps independently, so if the Ingress deletion fails but the scale to 0 succeeds, the LB keeps billing (≈ $0.6/day) and the `avivops-left-running` alert (pod uptime > 3 h) **stays silent**: only the red run and GitHub's failure email signal it; (ii) if `restore` never runs (a GitHub outage, a force-cancel, which GitHub documents as bypassing `always()`: not re-checked today), the pod stays up and the alert fires after 3 h.
    - **Post-run check (part of M12.5's acceptance):** once the E2E has finished I verify, read-only: `deploy/workload.sh status` = `paused` (replicas 0, no Ingress); `gcloud compute forwarding-rules list`, `target-https-proxies list` and `url-maps list` empty; `avivops-ip` back to `RESERVED`. Anything left over → you run `deploy/workload.sh pause` straight away and I re-check.
13. **Authentication proof without impersonation.** You can't mint tokens for the new SAs (Owner lacks `getAccessToken`), and granting yourself Token Creator would widen a live identity. M12 proves the new identities **exist with exactly the planned bindings** (`get-iam-policy`, read-only); M14 proves they **work**. The planner's "no secret values" is proven in M12 from the role definitions (S15, repeatable), and in M14 with the planner's own token through `secrets/…:testIamPermissions` for `secretmanager.versions.access` (reports the permission without reading anything).

## Expected first plan (M12.4)
**11 to import, 26 to add, 0 to change, 0 to destroy** (*Trimmed 2026-12-19, M12.0b*: was 32 to add in M12.0).
- Import (11): pool `github`, provider `github-actions`, `github-deployer`, its 3 bindings (B1–B6); APIs `iam`, `iamcredentials`, `sts`, `cloudresourcemanager`, `storage`.
- Add (26):
  | Resource | Count |
  |---|---|
  | state bucket | 1 |
  | bucket IAM members (`github-terraform` `objectAdmin`, `github-planner` `objectViewer`) | 2 |
  | WIF pools (`github-terraform`, `github-planner`) | 2 |
  | WIF providers (one per new pool) | 2 |
  | service accounts (`github-terraform`, `github-planner`) | 2 |
  | `workloadIdentityUser` members (one per new SA, its own pool) | 2 |
  | custom role (`avivopsSecretObjectAdmin`) | 1 |
  | project IAM members (`github-planner` 7, `github-terraform` 6) | 13 |
  | repository IAM member (`github-terraform` → `roles/artifactregistry.admin` on `avivops`) | 1 |
- No manual IAM step after the apply (5a withdrawn).
- **Any "change" on an imported resource stops us**: we fix the code, never the live resource, and re-plan.

## Subtasks (in order)

| # | Who | Subtask | Output | Depends on |
|---|---|---|---|---|
| **M12.0** | me | Commit this plan (with your decisions recorded). ✅ `987a2ca` | this file | your approval |
| **M12.0b** | me | Commit the trims (this amendment) and D20/D19 in 02. | this file, 02 | your approval |
| **M12.1** | me | `infra/bootstrap/`: `versions.tf` (`required_version = "1.17.3"`, google `8.12.0`), `providers.tf`, `variables.tf` + `terraform.tfvars` (project, number, region, repository ID and name: IDs only), `apis.tf`, `bucket.tf`, `wif.tf` + `iam.tf` for the existing identities, `imports.tf` (B1–B6 + 5 APIs), `outputs.tf` (provider names, SA emails); `.gitignore`; `terraform init` (local, downloads the provider, no GCP call) + `providers lock` for both platforms; `fmt -check`, `validate`. | code, lock file | M12.0 |
| **M12.2** | me | New identities: 2 pools, 2 providers, 2 SAs, 1 custom role, their project, bucket and repository members and WIF bindings (decisions 1, 5, 7). `fmt`, `validate`. | code | M12.1 |
| **M12.3** | me | `tests/avivops/test_infra_policy.py`, **essentials only** (*Trimmed, M12.0b*): Terraform and provider versions pinned and the lock file present; no `_iam_policy`/`_iam_binding`, no `google_service_account_key`, no `google_secret_manager_secret_version`; bucket guards (prevent_destroy, versioning, PAP, uniform access, `force_destroy = false`); `prevent_destroy` on pools, providers, SAs and the custom role; one provider per pool, each SA bound to its own pool only; the imported mapping/condition = 05's text exactly; the planner holds no `*.admin`, `secretAccessor` or basic role, and the custom secrets role has no `secretmanager.versions.*`; no `@` except `iam.gserviceaccount.com` in `infra/`. | tests | M12.2 |
| **M12.4** | **you**, guided | (1) `gcloud services enable cloudresourcemanager.googleapis.com`; (2) `gcloud auth application-default login`; (3) `terraform init` → `plan -out` → we review it together (expect the numbers above) → `apply`; (4) I add `backend.tf`, you run `init -migrate-state` and delete the local state; (5) `plan` → **no changes**. Then I verify read-only: bucket settings, `keys list --managed-by=user` on all three SAs (empty), the pools/providers and their IAM, the deployer's three bindings unchanged. | live bootstrap, `backend.tf` | M12.3 |
| **M12.5** | **you**, guided | *Actions → deploy → Run workflow* on `main` (paused path), then its automatic E2E (decision 12, ≈ $0.02–0.03). I check both runs, then the **post-run check** (state `paused`, no forwarding rules/proxies/URL maps, `avivops-ip` `RESERVED`). | proof | M12.4 |
| **M12.6** | me | Remove the import blocks (plan still empty, run by you); `infra/README.md`; 04 N-2 (CRM enable, ADC, bootstrap planned locally only, the accepted state-bucket risk from 5a, rebuild order incl. the repository-level grants); roadmap M12 ✅ as built; README status; PR-readiness (pytest, ruff, `fmt`, `validate`, the personal-data grep); push; one PR; the M13 hand-off prompt. | docs, PR | M12.5 |

After each subtask: `uv run pytest`, `uv run ruff check .`, one commit, a short report, then I wait for your "continue". **Order note:** the apply (M12.4) happens from this branch, before the merge, as M11's plan intended for bootstrap: the PR then contains exactly what was applied, and later bootstrap changes follow 04 N-2 (merge, then apply).

## Acceptance criteria
- First plan = 11 import, 26 add, 0 change, 0 destroy; after the apply and the migration, `terraform plan` = no changes.
- State in `gs://aviv-517610-tfstate/bootstrap/`; bucket versioned, uniform access, public access prevention enforced, `prevent_destroy`; its IAM policy has the two planned members (plus Google's default convenience bindings: accepted, 5a).
- Pool `github`, provider `github-actions` and `github-deployer`'s three bindings identical to 05's inventory (re-read after the apply).
- No user-managed keys on `github-deployer`, `github-terraform`, `github-planner`.
- The manual deploy run (and its E2E) pass; the post-run check shows the workload paused, no forwarding rules, proxies or URL maps, and `avivops-ip` `RESERVED`.
- No secret value, email address or channel detail in code, tfvars, plans or docs; all tests and `ruff` green.

## Cost
Bucket: a few KB in `us-central1` (inside the free tier; versions and 7-day soft delete negligible). APIs, identities, IAM: free. M12.5: ≈ $0.02–0.03 (decision 12). The static IP's ≈ $0.24/day runs anyway.

## Risks
- **An imported identity changes on apply** (e.g. the provider's mapping or condition differs by a character): the plan shows it as a change; we stop and fix the code. The offline test pins the text to 05's.
- **A new provider admits more than intended:** each is in its own pool (decision 1), so the worst case is its own SA, whose roles are bounded (decision 7).
- **A pool or provider gets deleted by mistake:** `prevent_destroy`; Google's 30-day undelete as the last resort (S4).
- **Missing permissions on the new identities** show up in M14/M17, fail closed, and are a one-line bootstrap PR.
- **The bucket name is taken:** the plan fails; we choose another before anything is created.
- **Local state lost before the migration:** it lives only minutes; worst case, re-import (all IDs are known).
- **Project Editors reach the state** (5a withdrawn): accepted; the state holds no secret values, and an apply converges to the reviewed code. Revisit with 5b.
- **The E2E's `restore` leaves the LB up** (decision 12, gap i): the post-run check catches it within minutes instead of the next day.

## Out of scope
`infra/production` (M13); any workflow change and `terraform` in CI (M14); changing the live provider, pool or deployer; the Compute Engine default SA's `roles/editor` (5b) and the `default-allow-*` firewall rules (05 observations); the certificate-renewal window (from 2026-12-29).

## Carried forward from M12 Step B
- **5b, node-SA hardening (outside Phase 2):** replace the Compute Engine default SA's `roles/editor` with `roles/container.defaultNodeServiceAccount` (or a dedicated node SA), per Google's GKE hardening guidance (S18). Until then, any project Editor can reach `github-terraform`'s permissions (and state) through `actAs`, and the state through the bucket's convenience bindings (5a, accepted). Changes the identity Autopilot's nodes run as: its own plan and test, not a side effect of another milestone.
- **E2E `restore` gap (decision 12, gap i):** an alert or check for a forwarding rule that outlives the pod (Phase 1 M9 already suggested "a forwarding rule older than an hour"). Not built; the post-run check covers M12.5.

---

## Implementation notes

### M12.1–M12.3: code and offline checks (me, 2026-12-19)
- M12.1 `8345998`: `infra/bootstrap/` for the existing identities, the bucket and the 5 APIs; 11 import blocks; lock file for `darwin_arm64` + `linux_amd64`. M12.2 `89aba4f`: the two new identities, pools, providers, the custom role and their members (static count 37 instances: 11 imports, 26 adds). M12.3 `71f367b`: `tests/avivops/test_infra_policy.py`, 16 tests; 13 mutations of the Terraform each fail a test. 859 passed, `ruff check .` clean.

### M12.4: the live bootstrap (you, guided; 2026-12-19/20)
Read-only pre-checks first (by me): `cloudresourcemanager` disabled; `gs://aviv-517610-tfstate` → 404 (name free); the live `github-actions` condition still identical to `wif.tf`; no ADC yet.

| Step | Who | Result |
|---|---|---|
| 1 | you | `gcloud services enable cloudresourcemanager.googleapis.com` → finished successfully; checked by me: `ENABLED` |
| 2 | you | `gcloud auth application-default login` → *Quota project "aviv-517610" was added to ADC*; checked by me (type and quota project only, not the token): `authorized_user`, `aviv-517610`, file mode `600` |
| 3 | you | `terraform init`; `terraform plan -out=bootstrap.tfplan` → **11 to import, 26 to add, 0 to change, 0 to destroy**. Read by me with `terraform show -json`: the 11 imports `no-op` with **zero attribute differences**; the 26 creates as in the code; no update, replace, delete, drift or deferred change |
| 4 | you | `terraform apply bootstrap.tfplan` → *Apply complete! Resources: 11 imported, 26 added, 0 changed, 0 destroyed.* Local state: 37 resources |
| 5 | me + you | `backend.tf` added (`gcs`, prefix `bootstrap`); `terraform init -migrate-state` → *Successfully configured the backend "gcs"!* Checked by me: `gs://aviv-517610-tfstate/bootstrap/default.tfstate` (52,706 bytes), 37 resources, same lineage as the local backup (serial 28 vs 27: the migration's own write). Terraform emptied the local `terraform.tfstate` itself; you then removed it, `terraform.tfstate.backup` and `bootstrap.tfplan` |
| 6 | you | `terraform plan` (state lock taken from GCS, 37 refreshed) → **No changes. Your infrastructure matches the configuration.** |

**Read-only verification afterwards (me, 2026-12-20):**
- Bucket: `US-CENTRAL1`, public access prevention `enforced`, uniform access on, versioning on, soft delete 604800 s (server default), no lifecycle rule. IAM: `github-terraform` `objectAdmin`, `github-planner` `objectViewer`, plus Google's convenience bindings (`projectOwner`/`projectEditor` → `legacyBucketOwner` + `legacyObjectOwner`; `projectViewer` → `legacyBucketReader` + `legacyObjectReader`), exactly as S16 documents: the accepted risk of 5a.
- **No user-managed keys** on `github-deployer`, `github-terraform`, `github-planner` (0 each).
- Pools `github`, `github-terraform`, `github-planner`, each `ACTIVE` with exactly one `ACTIVE` provider.
- `github-actions` after the import: condition **identical** to 05's text, the same 5 mapped attributes, no allowed audiences, display name unchanged.
- `workloadIdentityUser` on each SA: one member each, naming its own pool only.
- Project roles: `github-deployer` `container.developer` (unchanged); `github-planner` the 7 read-only roles; `github-terraform` the 5 predefined roles + `avivopsSecretObjectAdmin`. AR repository `avivops`: `github-deployer` `writer` (unchanged), `github-terraform` `admin`. Custom role: `GA`, the 7 `secretmanager.secrets.*` permissions only.
- Cost: nothing billable (a ~50 KB object).
- **Test change with `backend.tf`:** the version test assumed a single `terraform {}` block and failed once `backend.tf` added a second (a test bug); it now selects the block with `required_version`, and a new test checks the `gcs` backend, bucket and prefix (02 §7). 17 tests in `test_infra_policy.py`; 860 passed, `ruff check .` clean.

### M12.5: Phase 1 still works with the imported identity (you + me, 2026-12-20)
- **Pre-check (me, read-only):** workload `paused` (replicas 0, no Ingress, image `75b5b5172ab8`); no forwarding rules, target proxies or URL maps; `avivops-ip` `RESERVED`; no run in progress; `main` at `8aa2ba4769c3`.
- **You** dispatched *deploy* on `main`. Both runs read by me with `gh run view` (job results and the scripts' own log lines):

  | Run | Jobs | Evidence |
  |---|---|---|
  | [deploy 50600528570](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/50600528570) (`workflow_dispatch`, 08:13–08:17 UTC) | `ci / image`, `ci / lint-test`, `deploy`: success | WIF login as `github-deployer` through `github/github-actions` (credentials file created); smoke test passed for `:8aa2ba4769c3`; `state before: paused`; Ingress not applied; rollout Ready; *state after: paused*; replicas restored to 0 |
  | [e2e 50600938553](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/50600938553) (`workflow_run`, 08:17–08:27 UTC) | `state`, `e2e`, `restore`: success | three more WIF logins; `state`: paused; resume: pod Ready after 17 s, stable HTTPS (3 rounds) after 419 s; sandbox PR #10 reviewed (16.1 s), the same comment updated after a push (11.0 s), PR closed and branch deleted, *e2e: passed*; `restore`: from live, Ingress deleted, replicas 0, read back `paused` |
- **Post-run check (me, read-only, 08:28 UTC):** `workload.sh status` = `paused` (image now `8aa2ba4769c3`); no pods; forwarding rules, target HTTPS proxies, URL maps and backend services all **0**; `avivops-ip` `RESERVED` (`34.117.122.90`, unchanged); the managed certificate `ACTIVE`, expiry 2027-01-28 (unchanged). A read-only `terraform plan -lock=false` on bootstrap afterwards: **no differences** (the runs didn't touch anything Terraform owns).
- **So:** the four WIF logins of Phase 1's workflows work through the imported pool, provider and `github-deployer` exactly as before; nothing in the deploy or E2E path changed.
- **Cost:** ~10 min of LB + pod (resume 08:18 → restore 08:27) ≈ $0.006 and two simple-path reviews ≈ $0.015 (Anthropic): ≈ $0.02, as estimated (decision 12). Actuals: the Anthropic Console, GCP billing a day later.

### M12.6: docs and PR (me, 2026-12-20)
- `infra/bootstrap/imports.tf` removed; comments in `wif.tf`/`apis.tf` updated. A read-only `terraform plan -lock=false` (me, with your ADC) afterwards: **no differences** (exit code 0 with `-detailed-exitcode`).
- New [`infra/README.md`](../../../infra/README.md): the two roots, the identities and their trust, the rules the tests enforce, how to change bootstrap, the one-time setup, the accepted limits and the rebuild order.
- 04 N-2 (done; CRM, ADC, local planning, the accepted bucket risk) and §6 rebuild order (CRM first; production applied locally; bootstrap re-applied); 03 M12 ✅ as built; README status, document table and provider pin.
- 02 D19/D20 were already updated in M12.0b.

### Carried forward from M12
- **M13:** `infra/production/` with backend prefix `production`, the 7 production APIs and the 12 resources of 05 (P1–P13) *(13: corrected in M13.3)*, planned and applied **locally by you** (04 N-3) with the ADC from M12.4; `google_project_service` there imports the 7 APIs (19 imports in all). `github-terraform`/`github-planner` exist but have never authenticated: M14 proves them (incl. `testIamPermissions` for the planner on a secret, decision 13).
- **M14:** CI plans production only (D20 as amended); `fmt`/`validate` for both roots; the planner's provider admits only `infra.yml` (any ref), `github-terraform`'s only `infra.yml@refs/heads/main` in `production`. Missing permissions fail closed and are a one-line bootstrap PR.
- **5b** (node SA `roles/editor`), **decision 12 gap (i)** (a forwarding rule outliving the pod): outside Phase 2, recorded above.
- Your ADC credential stays on the laptop (needed for M13); `gcloud auth application-default revoke` afterwards is optional.
- From 2026-12-29: certificate renewal live window (before 2027-01-28); before 2027-03-15: renew the E2E token.

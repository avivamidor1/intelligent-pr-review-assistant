# 02 — Phase 2 Architecture Proposal: GitOps-style deployment

> AvivOps Phase 2 · Step A · written 2026-12-17 · **approved 2026-12-18.** Decisions continue Phase 1's numbering (D1–D13) as **D14–D25**. Resource names, roles and flags here are the proposal; each milestone's Step B plan confirms them against the live project and the current tool docs.

Guiding idea: **describe, don't rebuild.** Everything already runs. Phase 2 writes it down as Terraform and Helm, takes it over in place (import / adopt), and from then on changes it only through pull requests.

---

## 1. Principles

1. **Git is the desired state.** A merge to `main` is the only routine way to change the backend. The console and the CLI are for reading, emergencies and the documented manual items ([04](04-manual-prerequisites.md)).
2. **One owner per object.** Terraform owns GCP resources; Helm owns Kubernetes objects; GKE owns what it derives from the Ingress (LB, certificate, NEGs). No object is managed by two tools.
3. **Adopt, don't recreate.** Imports and Helm adoption must show "no changes" before anything is changed on purpose.
4. **Least privilege per step.** Planning reads, applying infrastructure and deploying the workload are three identities with three scopes.
5. **No secret values in Git, in Terraform state, or in public logs.**
6. **Same habits as Phase 1:** offline tests for every policy, pinned tools and actions, one pipeline at a time, cheap by default.

## 2. Overview

```mermaid
flowchart LR
    subgraph GitHub["GitHub (public repo)"]
        PR[Pull request] -->|ci.yml| CHK["lint-test · image<br/>infra: fmt/validate/plan<br/>chart: lint/template/tests"]
        M[Merge to main] -->|deploy.yml| P
    end
    subgraph P["deploy.yml (one at a time)"]
        direction TB
        CH[changes] --> IA["infra-apply<br/>(if infra/** changed)"]
        IA --> B["build → smoke test → push :sha12<br/>(unchanged)"]
        B --> H["helm upgrade --install<br/>--rollback-on-failure --wait"]
    end
    P -->|workflow_run| E2E[e2e.yml]
    IA -->|github-terraform| GCP[(GCP: AR, cluster, secrets+IAM,<br/>IP, DNS record, alerts)]
    H -->|github-deployer| K8S[(GKE: Helm release avivops)]
    CHK -->|github-planner, read-only| GCP
    BOOT["infra/bootstrap<br/>(you, laptop)"] --> ID[(state bucket, WIF providers,<br/>CI service accounts)]
```

| Layer | Tool | Applied by | When | State |
|---|---|---|---|---|
| Bootstrap: state bucket, WIF pool/providers, CI service accounts and their project roles, APIs CI auth needs | Terraform `infra/bootstrap/` | **You**, from your laptop | Rarely (setup, a new identity) | GCS bucket, prefix `bootstrap` |
| Production infrastructure: APIs, Artifact Registry, cluster, secrets + IAM, static IP, DNS record, alert policies | Terraform `infra/production/` | CI (`github-terraform`) on merge | When `infra/**` changes | GCS bucket, prefix `production` |
| Workload: ServiceAccount, SecretProviderClass, Deployment, BackendConfig, Service, ManagedCertificate, FrontendConfig, Ingress (when live) | Helm chart `deploy/helm/avivops/` | CI (`github-deployer`) on merge | When the app, the chart or its values change | Helm release history in the namespace |
| Image | Docker, Artifact Registry | CI, as in Phase 1 | Same trigger as the workload | — |

## 3. Repository structure (new and changed)

```
infra/
  bootstrap/            main.tf, variables.tf, outputs.tf, backend.tf, versions.tf, .terraform.lock.hcl
  production/           providers + one file per area: apis.tf, registry.tf, cluster.tf,
                        secrets.tf, network.tf (IP + DNS record), monitoring.tf, imports.tf,
                        terraform.tfvars (non-secret, non-personal values only), .terraform.lock.hcl
  README.md             what each root holds, how to plan/apply by hand, import notes
deploy/
  helm/
    avivops/            Chart.yaml, values.yaml (defaults), templates/*.yaml, README.md
    values-production.yaml   the declared state: live, image repository, host, IP name, settings
  monitoring/           alert-*.json (unchanged; now read by Terraform)
  smoke-test.sh         unchanged
  workload.sh           status / resume / pause through Helm (E2E and emergencies)
  deploy.sh             removed (M16)
  k8s/                  removed (M16), after the chart has taken over
  artifact-registry-cleanup.json   removed (M13), now Terraform
.github/workflows/      ci.yml (+ infra job; Helm in lint-test), deploy.yml (+ changes, infra-apply; helm),
                        infra.yml (reusable: plan or apply), e2e.yml (state from Git)
tests/avivops/          test_k8s_manifests.py → test_helm_chart.py (rendered chart); new test_infra_policy.py;
                        test_workflows.py, test_workload_script.py updated; test_deploy_script.py removed
```

## 4. Architectural decisions

### D14 — Terraform owns GCP, Helm owns the cluster, Actions triggers both
- **Problem:** the requirement names all three tools; they must not fight over objects.
- **Alternatives:** Terraform's Helm/Kubernetes providers (one tool, one apply; but cluster objects end up in Terraform state, a Terraform outage blocks app deploys, and the requirement asks for Helm for the workload); Argo CD/Flux pulling from Git (true pull-based GitOps; one more system to run inside a cluster that is paused most of the time); Config Connector (GCP resources as Kubernetes objects; ties infra to the cluster's existence); OpenTofu (compatible fork; the requirement says Terraform).
- **Why:** each tool does what it's best at, the boundary is easy to state and to test, and GitHub Actions is already the trusted pipeline. "GitOps-style" here means push-based: Git is the source of truth and every change goes through a reviewed PR and an automatic apply.
- **Boundary rules:** Terraform never creates Kubernetes objects; Helm never creates GCP resources; names that cross the boundary (static IP name, secret names, the KSA principal, project ID) are duplicated on purpose and **cross-checked by an offline test** (D21).

### D15 — Two Terraform roots: bootstrap (you) and production (CI)
- **Problem:** CI needs a state bucket and identities before it can run Terraform; and an identity that can create identities can grant itself anything.
- **Alternatives:** one root applied by CI (the admin SA could widen its own WIF condition: a privilege-escalation path); bootstrap by `gcloud` commands in a doc (Phase 1's approach; not declarative).
- **Why:** bootstrap is still code, reviewed in PRs, but applied only with your own credentials. The CI apply identity holds **no project-IAM-admin role**: all project-level role bindings live in bootstrap. Production only sets resource-level IAM (per-secret access).
- **Contents of bootstrap:** the state bucket; APIs needed for CI auth; the existing WIF pool and provider (imported) plus new providers; `github-deployer` (imported), `github-terraform`, `github-planner`; their project and resource roles.

### D16 — State in a GCS bucket, created by bootstrap
- **Alternatives:** Terraform Cloud/HCP (another account and service); local state (not shareable with CI).
- **Why:** GCS supports state locking, lives in the same project, costs ≈ nothing. Bucket settings: uniform access, public access prevention enforced, versioning on (recovers a bad state write), no lifecycle deletion of noncurrent versions before 30 days.
- **Chicken and egg:** bootstrap first runs with local state, creates the bucket, then `terraform init -migrate-state` moves its own state into the bucket (prefix `bootstrap`). Documented in 04 and M12.
- **State contents:** resource attributes only. No secret values exist in this Terraform code (D18), so the state holds none; it does hold things like the cluster CA certificate and endpoint, so the bucket is private to you and the two Terraform identities.

### D17 — Adopt existing resources in place
- **Problem:** everything already exists; recreating the cluster, the IP or the certificate would cost downtime, a new IP (new DNS, new `FORWARDED_ALLOW_IPS`) and a new certificate.
- **How:** Terraform `import` blocks in code (reviewed like any change, applied once), with `terraform plan -generate-config-out` as a first draft for complex resources (the Autopilot cluster). Helm adoption by adding Helm's ownership label and release annotations to the existing objects, then `helm upgrade --install` (D21).
- **Acceptance:** the import plan says *N to import, 0 to add, 0 to change, 0 to destroy* (in-place changes allowed only if listed and explained in the milestone plan); the Helm adoption server dry run changes nothing but metadata.
- **Guards:** `deletion_protection = true` on the cluster; `lifecycle { prevent_destroy = true }` on the cluster, the static IP, the DNS record, the secrets, the AR repository and the state bucket. A plan that would destroy or replace one of them fails, so the PR check goes red.

### D18 — Secret values stay out of Terraform
- **Alternatives:** `google_secret_manager_secret_version` with values from CI secrets (the value would sit in Terraform state and need a GitHub secret per value); SOPS-encrypted files (a key to manage).
- **Why:** Terraform manages the secret **objects** and **who can read them**; you add values with `gcloud secrets versions add … --data-file=-` exactly as in Phase 1 (runbook "Rotating secrets"). Nothing secret enters state, plans or public logs. A pod restart picks up a new version (`versions/latest`, D9).
- **Consequence:** creating a brand-new secret is two steps: a PR (the secret and its IAM), then you add the first version. Documented in 04.

### D19 — Three CI identities, each bound to one workflow
| Identity | Used by | Can | Bound to (WIF) |
|---|---|---|---|
| `github-planner` (new) | the `infra` job in `ci.yml` on PRs | read the production resources (narrow predefined read-only roles, no basic role: *amended 2026-12-19*, list in [06 decision 7](06-m12-plan.md#decision-7--the-new-identities-roles-05-q7)), read state (`storage.objectViewer` on the bucket; plans run with `-lock=false`) | this repository's ID + the reusable workflow `infra.yml`; any ref (read-only, so PR branches are fine; fork PRs get no OIDC token) |
| `github-terraform` (new) | `infra.yml`, called from `deploy.yml` on `main` | admin roles on the services it manages (container, Artifact Registry, Secret Manager, compute addresses, DNS, monitoring, service usage), read/write state; **no project IAM admin** | repository ID + `refs/heads/main` + environment `production` + the reusable workflow `infra.yml` (the `job_workflow_ref` claim) |
| `github-deployer` (existing) | image push, `helm upgrade`, `e2e.yml` | unchanged: AR writer on `avivops`, `container.developer` | unchanged condition (`deploy.yml`, `e2e.yml`, `main`, `production`) |

- **Why separate:** a PR can plan but not change anything; the workload deploy can't touch infrastructure; the infrastructure identity is usable only by one reviewed workflow on `main`. The exact claims and the final role list are verified in M12 Step B (mapping `job_workflow_ref` needs a new attribute on the provider).
- **As decided in M12 Step B (2026-12-19, [06](06-m12-plan.md)):** each new identity has **its own WIF pool and provider** (Google: one provider per pool; a `principalSet` is pool-wide); `github-planner` has 7 predefined read-only project roles + `objectViewer` on the bucket; `github-terraform` has predefined admin roles per service (Artifact Registry on the `avivops` repository only) and one custom role for secret objects without access to secret values.

### D20 — One pipeline: plan on PRs, apply on merge, infra before app
- **PRs (`ci.yml`):** new job `infra` (always runs): `terraform fmt -check` and `validate` for both roots; if the PR changes `infra/**`, `terraform plan` for **production only** with `-lock=false`, summary in the job summary. *Amended 2026-12-19 (M12.0b, [06](06-m12-plan.md)):* bootstrap is **not** planned in CI (it was "informational" here before). It changes rarely and only you apply it, so you plan it locally before the merge and the PR records that plan; this also keeps the planner's roles to what production needs. Unchanged PRs (including Dependabot's, which are expected to get no OIDC token; confirmed in M14) pass in seconds, so `infra` can be a **required check**. New job `chart`: `helm lint`, `helm template` for the paused and live renderings, and the chart policy tests (or folded into `lint-test`; decided in M15 Step B).
- **Merge (`deploy.yml`):** `changes` (which paths changed, from the push's diff) → `infra-apply` (calls `infra.yml`: plan, refuse if the plan destroys or replaces anything, apply the saved plan; only if `infra/**` changed) → `deploy` (build, smoke test, push: unchanged; then Helm; only if the app, the chart or its values changed; runs after `infra-apply` succeeded or was skipped) → `e2e.yml` via `workflow_run`, as today.
- **Why one workflow:** a PR that adds a secret's IAM and a chart change that uses it applies in the right order; `concurrency: deploy-production` already serialises everything.
- **No approval gate (P4):** the reviewed PR plan is the approval, as Phase 1 decided for deploys. The "no destroy/replace" check in `infra.yml` plus `prevent_destroy` stop accidents. A required reviewer on an `infrastructure` environment can be added later in one setting.
- **Paths:** `deploy.yml` triggers gain `infra/**`; docs-only merges still deploy nothing.
- **As built in M14 (2026-12-22, [08](08-m14-plan.md)):** (a) "the infrastructure changed" also covers `deploy/monitoring/**` (Terraform reads the alert JSON) and `infra.yml` itself, one list in `infra/changed.sh`; (b) the no-destroy check is `infra/check_plan.py`, an allow-list that also refuses `forget`, and it runs on PR plans too; (c) the app deploy still runs on every `deploy.yml` run, so an infrastructure-only merge also triggers the E2E: "only if the app changed" is deferred to M16; (d) `deploy` also requires `changes` to have succeeded; (e) the required check is named `infra / plan`; `validate` runs only when the infrastructure changed; (f) on every plan, `testIamPermissions` with the planner's own token shows it can't write or read secret values.
- **Decided in M15 (2026-12-22, [09](09-m15-plan.md)):** no `chart` job. The chart checks are pytest tests in `lint-test`, which installs Helm; no new required check.
- **As built in M16 (2026-12-24, [10](10-m16-plan.md)):** `changes` compares with the last *successful* `deploy.yml` run, for the infrastructure (`infra/changed.sh`) and the app (`deploy/changed.sh`); the deploy runs only if the app or the chart changed, and the E2E only if something was deployed. *M17 ([11](11-m17-plan.md), decision 3):* if the last completed run didn't succeed, everything counts as changed, so a revert after a failed deploy is deployed.

### D21 — The Helm chart
- **Scope:** one chart, `deploy/helm/avivops/`, one release `avivops` in namespace `avivops`; templates are today's `10`–`60` manifests, byte-for-byte where GKE cares (the Service's NEG annotation).
- **Values (production):** `live`, `image.repository`, `image.tag` (`required`: rendering fails without it, so the bootstrap-tag trap of Phase 1 disappears), `host`, `staticIpName`, `forwardedAllowIps`, `githubAppClientId`, `allowedAccountIds`, `logLevel`, resources, the three secret names. No secret values.
- **Not in the chart:** the Namespace (Helm should not own it: an uninstall would delete everything in it). It already exists; `--create-namespace` covers a rebuilt cluster.
- **Kept on uninstall:** the ManagedCertificate carries `helm.sh/resource-policy: keep`, so a mistaken uninstall doesn't restart the 60–90-minute provisioning.
- **Command (Helm 4):** `helm upgrade --install avivops deploy/helm/avivops -n avivops -f deploy/helm/values-production.yaml --set image.tag=<sha12> --rollback-on-failure --wait --timeout 10m`. A failed rollout rolls the release back automatically (an improvement on Phase 1, where a failed live deploy left the broken pod for a manual rollback).
- **Release storage:** Helm keeps release history in Kubernetes Secrets of type `helm.sh/release.v1` (rendered manifests, no secret values here). This is a deliberate exception to Phase 1's "no Secret objects" rule, which was about secret values; `--history-max 10`.
- **Cross-layer test:** an offline test checks that the names shared with Terraform match (IP name, secret names, KSA principal, project, AR path).
- **Adoption (one time, M16):** add `app.kubernetes.io/managed-by=Helm` and the annotations `meta.helm.sh/release-name=avivops`, `meta.helm.sh/release-namespace=avivops` to the existing objects, server dry run, then the first `helm upgrade --install` from your laptop on the paused path. Verified against the Helm docs in M16 Step B.
- **As built in M15 (2026-12-24, [09](09-m15-plan.md)):** (a) the tag and every other value are required by `values.schema.json`, not by the template function `required`, which `helm lint --strict` lets pass; the schema also refuses wrong types and unknown keys; (b) the deploy must pass the tag with **`--set-string`**, not the `--set` above and in D23: an all-digit tag would become a number; (c) object names are literal, not derived from the release name; (d) Helm orders the custom resources after the Deployment and the Ingress, which only matters on a rebuilt cluster (M16 Step B).
- **As built in M16 (2026-12-24, [10](10-m16-plan.md)):** (a) the command adds `--reset-values` and `--force-conflicts` (Git wins over the last release and over manual changes) and uses `--timeout 5m`; (b) Helm 4 applies server-side, so `kubectl`'s ownership of the fields had to move to Helm first, otherwise the next image change is a conflict; (c) the adoption uses `--take-ownership` instead of labels added by hand, and never `--rollback-on-failure`, which uninstalls a failed first install; (d) a rebuilt cluster starts with `live: false`, so the order of the custom resources doesn't matter.

### D22 — The paused/live state is declared in Git (P1)
- **Problem:** Phase 1's deploys *read* the state from the cluster and keep it. Under GitOps, Git must say whether the backend is live.
- **Design:** `live: false` in `values-production.yaml` renders replicas 0 and no Ingress; `live: true` renders replicas 1 and the Ingress. Every deploy applies what Git says. **Resume for a demo or the certificate renewal = a PR setting `live: true`; pause = a PR setting it back.**
- **The one exception, E2E:** after each deploy, if Git says `live: false`, `e2e.yml` resumes temporarily (`workload.sh resume` → `helm upgrade --reuse-values --set live=true`, then the same 3-stable-rounds HTTPS wait), runs the E2E, and its `always()` restore job pauses again (`--set live=false`). The state job reads `live` from the values file at that commit, not from the cluster.
- **Manual pause/resume** (`workload.sh` from the laptop) still works for emergencies, but it is drift: the next deploy puts back what Git says. Documented in the runbook.
- **As built in M16:** `workload.sh declared` reads Git's state and `verify` checks the cluster against it after every deploy. `pause` falls back to `kubectl` if Helm fails, and still reports the failure. The E2E uses the deployed commit's files.
- **Consequences:** (a) a deploy while paused no longer starts a pod to prove the image in the cluster; the image smoke test before the push and the E2E after every deploy (which resumes) cover it. (b) A pause by PR costs one CI run (a rebuild of the same code, ~5 min, free on a public repository). (c) The `avivops-left-running` alert fires during an intended live window, as today.

### D23 — Image build and tag unchanged (P2)
- The image is built, smoke-tested and pushed exactly as in Phase 1, tagged with the merge commit's first 12 hex characters, and passed to Helm with `--set image.tag`. The tag is a function of the commit, so the deployed state is still fully determined by Git.
- **Alternative rejected:** a bot commit writing the tag into the values file (the `main` ruleset allows no bypass, and it doubles the commits).
- **Rollback** = a revert PR (Git stays the truth). An emergency rollback without a merge is `helm upgrade --reuse-values --set-string image.tag=<older>` (drift until the next deploy; *changed in M16*: not `helm rollback`, because the E2E leaves revisions with `live: true`).

### D24 — Alert policies, AR cleanup, channel and budget (P5, P6)
- **Alert policies:** `deploy/monitoring/alert-*.json` stay the reviewed source and keep their tests; `monitoring.tf` reads them with `jsondecode(file(…))` and maps them onto `google_monitoring_alert_policy` (imported, so the policy IDs in the runbook stay valid). The notification channel is attached by ID from `terraform.tfvars` (a resource ID is not personal data). If the JSON-to-HCL mapping turns out too awkward in M13, fall back to HCL with rewritten tests (decided in M13 Step B).
- **AR cleanup:** moves into the repository resource's `cleanup_policies`; the JSON file goes.
- **Stay manual:** the email channel (its address would be public in this repository) and the budget (`google_billing_budget` needs rights on the billing account, which no CI identity should hold).

### D25 — One environment, no staging (P8)
- Terraform applies straight to production, as Phase 1 deploys do. Guards: PR plan review, the no-destroy check, `prevent_destroy`, `deletion_protection`, Helm's automatic rollback, the E2E after every deploy. A staging cluster would double the fixed costs (the GKE free tier covers one cluster) for a single-user project.

## 5. Security boundaries

| Concern | Control |
|---|---|
| Who can change infrastructure | Only a merged PR on `main` (ruleset: required checks, no bypass), through `infra.yml` in environment `production`, as `github-terraform` |
| Who can change identities | Only you, applying `infra/bootstrap` locally |
| PR code reading the project | `github-planner` is read-only; plans don't lock or write state |
| Secrets | Values never in Git, Terraform, Helm values, plans or logs; only Secret Manager (D18) |
| Public logs | No `sensitive` outputs printed; plan summaries list resources, not attribute dumps of anything sensitive; no personal data in `*.tfvars` |
| Supply chain | Terraform and provider versions pinned (`required_version`, `.terraform.lock.hcl` committed); Helm version pinned in CI; setup actions pinned by SHA; Dependabot keeps Actions current (Terraform providers updated by hand, since Dependabot PRs can't plan) |
| Accidental destruction | `prevent_destroy`, `deletion_protection`, the no-destroy check, versioned state bucket |

## 6. Failure handling

| Failure | Effect | Recovery |
|---|---|---|
| `terraform plan` red on a PR | Can't merge (required check) | Fix the PR |
| Plan on merge wants to destroy/replace | `infra-apply` fails before applying; the app deploy doesn't run | Revert or fix; if intended, a dedicated PR that removes the guard first, applied by you |
| `terraform apply` fails midway | Partial apply; state records what was done; app deploy skipped | Re-run the job or fix forward; state lock released by Terraform (manual `force-unlock` documented) |
| Drift (console edit) | Next plan shows it | The next apply reverts it; the weekly drift plan (Q1) reports it early |
| `helm upgrade` fails (rollout not Ready while live) | `--rollback-on-failure` restores the previous revision; workflow red. Down until then (`Recreate`) | Fix forward or revert PR |
| Helm release stuck `pending-upgrade` (job killed) | Next upgrade refuses | `helm rollback avivops <last good>` (runbook) |
| E2E restore fails | LB may stay up (≈ $0.6/day); `avivops-left-running` fires after 4 h | `deploy/workload.sh pause` (now through Helm) |
| Cluster deleted outside Terraform | The next plan shows it missing and creates it (`prevent_destroy` only blocks destroying); the next deploy reinstalls the release with `--create-namespace` | Runbook "rebuild"; secrets, IP, DNS and images survive outside the cluster |

## 7. Testing strategy (additions)

| Layer | What | Where | Paid? |
|---|---|---|---|
| Terraform static | `fmt -check`, `init -backend=false` + `validate`, both roots | CI on every PR | No |
| Terraform policy | Offline pytest on the `.tf` text: guards present, no secret versions, no authoritative IAM (`*_iam_policy`, `*_iam_binding`), GCS backend, no personal data in tfvars | CI on every PR | No |
| Terraform plan | Real plan against the project (read-only) | CI on PRs touching `infra/**` | No |
| Helm | `helm lint`; `helm template` for `live: true` and `live: false`; Phase 1's manifest policy tests on the rendered output; the Terraform/Helm name cross-check | CI on every PR | No |
| Workflows, `workload.sh` | Offline tests updated (fake `helm` instead of fake `kubectl` where needed) | CI on every PR | No |
| Representative changes | The M17 matrix, each through a real PR and merge | By hand, recorded in M17 | Cents (live windows) |
| E2E | Unchanged, after every deploy | `e2e.yml` | ≈ $0.03 a run |

## 8. Operations: before and after

| Task | Phase 1 | Phase 2 |
|---|---|---|
| Deploy code | merge → `deploy.sh` (keeps cluster state) | merge → Helm (applies Git's state) |
| Resume / pause | `deploy/workload.sh resume/pause` | PR flipping `live`; `workload.sh` only for E2E and emergencies |
| Rollback | `deploy.sh <older tag>` | revert PR; emergency `helm rollback` |
| Change a setting (e.g. log level) | edit `30-deployment.yaml`, merge | edit `values-production.yaml`, merge |
| Change infrastructure (e.g. AR retention, an alert threshold) | `gcloud …` by hand, then update docs | edit `infra/production/…` or `deploy/monitoring/…`, review the plan, merge |
| New secret | `gcloud secrets create` + IAM by hand | PR (secret + IAM) → you add the value |
| Rotate a secret value | `gcloud secrets versions add` + restart | unchanged (D18) |
| Certificate renewal | resume for a while, pause | PR `live: true`, PR `live: false` |
| Rebuild the cluster | documented `gcloud` commands | `terraform apply` (CI) + a deploy |

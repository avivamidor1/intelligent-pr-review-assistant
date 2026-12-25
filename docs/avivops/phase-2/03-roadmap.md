# 03 — Implementation Roadmap (AvivOps Phase 2)

> Milestones continue Phase 1's numbering: **M11–M17**, subtasks `M<n>.<k>`. Status legend: ⬜ not started · 🟨 in progress · ✅ done. Every milestone starts with Step B (plan + approval, written as `05-m11-plan.md`, `06-m12-plan.md`, …) and every subtask with Step C (explanation + approval).
> *(you)* marks steps you run with your own credentials; everything else is code and docs in the milestone's branch.

## Dependency overview

```mermaid
flowchart LR
    M11[M11 Baseline & inventory] --> M12[M12 Terraform bootstrap]
    M12 --> M13[M13 Terraform production stack: imports]
    M13 --> M14[M14 Terraform in CI]
    M11 --> M15[M15 Helm chart, offline]
    M14 --> M16[M16 Helm in CI: adoption, deploy.sh removed]
    M15 --> M16
    M16 --> M17[M17 Representative changes, runbook, docs]
    X1{{You: install Terraform + Helm}} --> M11
    X2{{You: apply bootstrap locally}} --> M12
    X3{{Live window: cert renewal from 2027-01-13}} -.-> M17
```

| # | Milestone | Status | Changes the live system? |
|---|---|---|---|
| M11 | Baseline & inventory | ✅ 2026-12-18 | No (read-only commands) |
| M12 | Terraform bootstrap | ✅ 2026-12-20 | Yes: new bucket, 2 service accounts, WIF providers; existing pool/provider/deployer imported unchanged |
| M13 | Terraform production stack (imports) | ✅ 2026-12-21 | Only Terraform state (imports); no resource changes |
| M14 | Terraform in CI | ✅ 2026-12-22 | Workflows; the first CI apply is a no-op |
| M15 | Helm chart (offline) | ✅ 2026-12-24 | No |
| M16 | Helm in CI | ✅ 2026-12-24 | Yes: Helm adopts the workload; deploys go through Helm |
| M17 | Representative changes, runbook, docs | 🟨 | Yes: the test matrix, each through a PR |

M15 can be developed in parallel with M12–M14 (it's offline), but it merges before M16 and nothing in M15 touches the cluster.

---

## M11 — Baseline & inventory

- **Objective:** start from verified facts and installed tools.
- **Why:** 01's inventory comes from Phase 1 records; the import code in M12–M13 must match what actually exists (cluster settings, IAM bindings, policy IDs).
- **Tasks:**
  - **M11.1** *(you)* Install Terraform and Helm (Homebrew); at the latest stable releases, pinned (README Q2).
  - **M11.2** Read-only inventory with your credentials (`gcloud … describe/list`, `get-iam-policy`, `kubectl get -o yaml`): APIs, AR repo and cleanup policy, cluster (full describe), secrets and their IAM, IP, DNS records, WIF pool/provider (mapping and condition), `github-deployer` roles, alert policies and the channel ID, the namespace's objects. Stored as a summary in `05-m11-plan.md` (no secret values, no email address).
  - **M11.3** Reconcile 01 with the inventory; list differences.
  - **M11.4** Write M12's Step B inputs (README Q1–Q3 are already answered).
- **Deliverables:** `05-m11-plan.md` with the inventory; updated 01 if needed.
- **Acceptance:** every resource in 01 §2 is confirmed (or corrected) with its identifier and the settings Terraform must reproduce.
- **Testing:** none (docs). `uv run pytest` still green.
- **As built (2026-12-18, [05-m11-plan.md](05-m11-plan.md)):** M11.1 Terraform 1.17.3 / Helm 4.3.3 (brew, pinned); M11.2 inventory with read-only commands only (raw output kept outside the repository); M11.3 15 differences, none in what exists, 01 and 04 corrected; M11.4 28 import IDs checked against provider 8.12.0, and seven open questions left for M12 Step B (WIF pool design: three pools recommended, undecided; `cloudresourcemanager` is off; the root of the repository-level AR binding; the API split; the state bucket; the provider pin; the new identities' roles). 843 passed, `ruff check .` clean.

## M12 — Terraform bootstrap

- **Objective:** Terraform has a remote state and CI has the identities it needs; existing identities are under code without any change.
- **Tasks:**
  - **M12.1** `infra/bootstrap/`: pinned versions, GCS backend; the state bucket (D16); APIs for CI auth; `import` blocks for the WIF pool `github`, provider `github-actions` and `github-deployer` with its bindings, written to match M11's inventory exactly.
  - **M12.2** New identities (D19): `github-planner` and `github-terraform`, their roles, and the WIF wiring (a provider or attribute mapping that exposes `job_workflow_ref`; the final shape decided in Step B from the auth docs).
  - **M12.3** Offline checks: `fmt`, `validate`, first `tests/avivops/test_infra_policy.py` (no authoritative IAM, guards on the bucket, backend set).
  - **M12.4** *(you)* `terraform init` with local state → `plan` (expect: imports + only the new objects) → `apply` → `terraform init -migrate-state` into the bucket.
  - **M12.5** Prove Phase 1 still works: *Actions → deploy → Run workflow* (paused path; its automatic E2E makes it ≈ $0.02–0.03) succeeds with the imported `github-deployer`.
  - **M12.6** Docs, PR.
- **Dependencies:** M11.
- **Acceptance:** the plan after apply is empty; state is in the bucket; the bucket is private, versioned; no user-managed keys on any SA; a manual deploy run passes.
- **Testing:** offline checks in CI (added to `ci.yml` here or in M14, decided in Step B); the manual deploy run.
- **As built (2026-12-19/20, [06-m12-plan.md](06-m12-plan.md)):** Step B decided the seven M11 questions (+ six more), then trimmed for a solo project (M12.0b; D20 amended: CI plans production only). M12.1–M12.2 `infra/bootstrap/`: three WIF pools with one provider each (`github` imported unchanged; `github-terraform`, `github-planner` new), `github-terraform` (predefined admin roles, AR admin on the repository only, one custom role for secret objects without values) and `github-planner` (7 read-only roles), the state bucket `aviv-517610-tfstate`, 5 APIs; Terraform 1.17.3 / google 8.12.0 exact, lock file for two platforms. M12.3 `test_infra_policy.py` (17 tests with M12.4's backend test; 13 mutations caught). M12.4 (you): `cloudresourcemanager` enabled, ADC, plan **11 import / 26 add / 0 change / 0 destroy** (imports with zero differences), apply, state migrated to `gs://aviv-517610-tfstate/bootstrap/`, plan empty; no user-managed keys. M12.5: deploy + automatic E2E passed through the imported identity, workload paused afterwards, ≈ $0.02. M12.6: import blocks removed (plan still empty), `infra/README.md`, 04 N-2 and rebuild order. Offline checks in CI: the pytest policy tests now; `terraform fmt`/`validate` in CI in M14. 860 passed, `ruff check .` clean.

## M13 — Terraform production stack (imports)

- **Objective:** every GCP resource in 01 §2.1 owned by Terraform is described in `infra/production/` and imported, with **no change** to the resources.
- **Tasks:**
  - **M13.1** Providers, backend (prefix `production`), `terraform.tfvars` (project, region, names, channel ID; nothing personal or secret).
  - **M13.2** APIs, Artifact Registry + cleanup policies (replaces `deploy/artifact-registry-cleanup.json`), static IP, DNS record (zone as a data source).
  - **M13.3** The Autopilot cluster: draft with `-generate-config-out`, trimmed to what we mean to manage, `deletion_protection`, `prevent_destroy`. The riskiest import: iterate on the plan until it shows no replacement and no unexplained change.
  - **M13.4** Secrets (objects only) and the per-secret `secretAccessor` members for the KSA principal.
  - **M13.5** Alert policies from `deploy/monitoring/*.json` via `jsondecode` (D24); imported by their IDs from M10.3. Fallback to HCL decided here if the mapping is awkward.
  - **M13.6** Policy tests extended (guards on cluster/IP/DNS/secrets/AR, no `google_secret_manager_secret_version`, tfvars has no `@`).
  - **M13.7** *(you)* `plan` with your credentials → review together → `apply` (imports only).
  - **M13.8** Docs (01 updated, `infra/README.md`), PR.
- **Dependencies:** M12.
- **Acceptance:** plan before apply = *N to import, 0 add, 0 change, 0 destroy* (or listed in-place changes we accept); after apply, plan is empty; cluster creation time, IP address, certificate, alert policy IDs unchanged.
- **Testing:** offline checks; the reviewed plans.
- **As built (2026-12-20/21, [07-m13-plan.md](07-m13-plan.md)):** subtasks regrouped (M13.1 skeleton, APIs, AR, IP, DNS; M13.2 secrets, alert policies; M13.3 cluster; M13.4 tests; M13.5 import; M13.6 docs). `infra/production/`: Terraform 1.17.3 / google 8.12.0 exact, lock file for two platforms, backend prefix `production`; the 7 APIs; AR with its cleanup policies (the JSON file deleted); the cluster from the `-generate-config-out` draft trimmed to 7 arguments (Autopilot, network, subnetwork, `REGULAR`, Secret Manager add-on, `deletion_protection`, `prevent_destroy`) with **zero differences and no `ignore_changes`**; 3 secrets (objects only; their label left unmanaged, your choice, because declaring it planned an in-place update) and their `secretAccessor` members; IP and A record (zone as a data source); the 3 alert policies from the JSON files via `jsondecode` (no HCL fallback needed). **20 imports, not 19** (P1–P13 are 13 resources; M11's "12" corrected). M13.4: `test_infra_policy.py` covers both roots (33 tests; 18 mutations caught). M13.5 (you): plan read with `show -json` (20 `no-op` imports, zero differences), apply **20 imported / 0 added / 0 changed / 0 destroyed**, plan empty; nothing in GCP modified (cluster `createTime`, IP, certificate, policy mutation times, secret etags unchanged); workload paused. M13.6: import blocks removed (plan still empty). 876 passed, `ruff check .` clean.

## M14 — Terraform in CI

- **Objective:** PRs show a plan; merges apply infrastructure automatically.
- **Tasks:**
  - **M14.1** `infra.yml` (reusable): `mode: plan | apply`; plan with `-lock=false` as `github-planner`, or plan → no-destroy/replace check (`terraform show -json` + `jq`) → apply the saved plan as `github-terraform`; summary in the job summary.
  - **M14.2** `ci.yml`: job `infra` (always runs: fmt/validate; plan when `infra/**` changed).
  - **M14.3** `deploy.yml`: triggers add `infra/**`; jobs `changes` → `infra-apply` (if infra changed) → existing deploy (if app changed; after infra succeeded or skipped).
  - **M14.4** Workflow tests updated (permissions, pinned actions, which job gets which identity, ordering, the no-destroy check present).
  - **M14.5** `drift.yml` (README Q1, approved): weekly read-only plan, report only; fails (email from GitHub) on drift.
  - **M14.6** *(you)* Ruleset: add `infra` as a required check.
  - **M14.7** Verification: the PR's own plan (no changes); after merge, the merge's `infra-apply` (no-op) and deploy pass; Dependabot's behaviour with OIDC confirmed.
- **Dependencies:** M13.
- **Acceptance:** a PR touching `infra/**` shows a plan; a merge applies it; a planned destroy fails the job before any change; `github-planner` can't write (an apply attempt with it fails).
- **Testing:** offline workflow tests; the live no-op run.
- **As built (2026-12-21/22, [08-m14-plan.md](08-m14-plan.md)):** subtasks regrouped (M14.1 guard and change detector; M14.2 `infra.yml` + `ci.yml`; M14.3 `deploy.yml`; M14.4 `drift.yml`; M14.5 the planner's first run; M14.6 ruleset; M14.7 docs; M14.8 the merge). The guard is Python (`infra/check_plan.py`), not `jq`, so it is tested offline, and it runs on PR plans too. "`github-planner` can't write" is shown with `testIamPermissions` instead of a failing apply attempt. "If app changed" deferred to M16. M14.5: `github-planner` logged in at the first try with no missing role, plan = **No changes**. M14.6 (you): `infra / plan` required. M14.8 (the merge): `github-terraform` logged in at the first try with no missing role, plan = **No changes** and nothing applied; deploy, E2E and the first drift run passed; workload paused. **Still open:** Dependabot's OIDC behaviour, read from its next PR.

## M15 — Helm chart (offline)

- **Objective:** a chart that renders exactly today's objects, tested like the manifests are today.
- **Tasks:**
  - **M15.1** `deploy/helm/avivops/` (D21): templates from `deploy/k8s/10`–`60`, `values.yaml` defaults, `values-production.yaml` with `live: false`, `required` image tag, the ManagedCertificate `keep` policy.
  - **M15.2** `test_k8s_manifests.py` rewritten to run on `helm template` output, for `live: true` and `live: false`; Helm installed in CI's test job.
  - **M15.3** Equivalence check: the chart rendered with today's tag equals `deploy/k8s/*.yaml` apart from Helm's labels (a test, deleted in M16 with `deploy/k8s/`).
  - **M15.4** Cross-layer name test (D21): chart values vs `infra/production` (if M13 is merged; otherwise added in M16).
  - **M15.5** Docs (chart README), PR. `deploy.sh` and `deploy/k8s/` still in use.
- **Dependencies:** M11 (Helm installed).
- **Acceptance:** `helm lint` clean; all ported policy tests pass on both renderings; equivalence test passes.
- **Testing:** offline only.
- **As built (2026-12-22/24, [09-m15-plan.md](09-m15-plan.md)):** subtasks regrouped (M15.1 chart; M15.2 policy tests and Helm in CI; M15.3 equivalence and cross-layer tests; M15.4 docs and PR; M15.5 the merge). Required values, including the image tag, come from `values.schema.json` instead of `required`. The live rendering equals `deploy/k8s/10`–`60` apart from the certificate's `keep` annotation (`helm template` adds no Helm labels). The checks run in `lint-test`, so no new required check. 54 deliberate faults, all caught; 983 passed, `ruff check .` clean. Nothing touched the cluster. M15.5 (the merge): deploy (still `deploy.sh`) and E2E passed, workload paused.

## M16 — Helm in CI (adoption, `deploy.sh` removed)

- **Objective:** deploys go through Helm and apply the state declared in Git.
- **Tasks:**
  - **M16.1** `deploy.yml`: replace `deploy/deploy.sh "$IMAGE"` with `helm upgrade --install … --rollback-on-failure --wait` (D21); keep the HTTPS check after a live deploy (`/healthz` 200, unsigned webhook 401).
  - **M16.2** `workload.sh` on Helm: `status` from the release and the cluster; `resume`/`pause` = `helm upgrade --reuse-values --set live=…` + today's waits; tests on a fake `helm`.
  - **M16.3** `e2e.yml`: the state job reads `live` from `values-production.yaml`; resume/restore through `workload.sh`.
  - **M16.4** Remove `deploy/deploy.sh`, `deploy/k8s/`, `tests/avivops/test_deploy_script.py`, the M15.3 equivalence test; update `test_workflows.py`, README links.
  - **M16.5** *(together, right before the merge)* Adoption (D21): server dry run, label and annotate the existing objects, first `helm upgrade --install` from your laptop on the paused path; check nothing was recreated (certificate, Service NEG, BackendConfig unchanged).
  - **M16.6** Merge; the merge's deploy (Helm, paused path) and its E2E (temporary resume through Helm, restore) pass.
  - **M16.7** Docs (k8s README replaced by the chart README, runbook sections for deploy/rollback/pause/resume), PR.
- **Dependencies:** M14, M15.
- **Acceptance:** no `kubectl apply` left in any workflow or script; a merge deploys through Helm; E2E green; `helm history avivops` shows the adoption and the merge's revision.
- **Testing:** offline tests; the merge's deploy + E2E.
- **As built (2026-12-24, [10-m16-plan.md](10-m16-plan.md)):** subtasks regrouped (M16.1 `workload.sh`; M16.2 a local rehearsal of the adoption; M16.3 `deploy.yml` and `deploy/changed.sh`; M16.4 `e2e.yml`; M16.5 removals; M16.6 docs and PR; M16.7 the adoption; M16.8 the merge). The adoption first moves field ownership from `kubectl` to Helm. Deploys and E2E runs are skipped when nothing in the app or chart changed (D20). 76 deliberate faults, all caught; 1036 passed, `ruff check .` clean. M16.7 (you): seven objects adopted, none recreated. M16.8 (the merge): deploy through Helm in 1 min 24 s, E2E passed, workload paused at revision 4.
- **Risk note:** between the adoption (M16.7) and the merge, no other merge may trigger the old `deploy.sh` (it would re-apply raw manifests over Helm-owned objects). Adoption is done minutes before the merge.

## M17 — Representative changes, runbook, docs

- **Objective:** prove that configuration changes made only in GitHub reach the backend, and close Phase 2.
- **Tasks:**
  - **M17.1** Run the test matrix below, one PR each (some can share a PR), recording the PR, the plan/diff, the run, the evidence and the cost.
  - **M17.2** Runbook: deploy, rollback (revert / `helm rollback`), pause/resume by PR, emergency manual pause, drift, state lock, rebuild, adding a secret.
  - **M17.3** Main README, `04-manual-prerequisites.md` final, Phase 2 README status.
  - **M17.4** PR. Phase 2 complete.
- **Dependencies:** M16. Best scheduled in the certificate-renewal live window (README Q3).

### Representative change matrix

> As planned in Step A. What was really done (R4, R7, R8 and R9 were adjusted) and the evidence: [11-m17-plan.md](11-m17-plan.md#results).

| # | Change (only in Git) | Layer | Expected result | Evidence |
|---|---|---|---|---|
| R1 | `logLevel: INFO → DEBUG` (and back) | Helm values | New revision, rollout, the Deployment's env shows the new value | `helm history`, `kubectl get deploy -o yaml`, DEBUG lines in Cloud Logging |
| R2 | `live: false → true`, later `→ false` | Helm values | LB created, HTTPS stable; later Ingress gone, 0 pods, certificate kept | `workload.sh status`, `gcloud compute forwarding-rules list`, `ssl-certificates list` |
| R3 | A code change | App | New image `:<sha12>` deployed; E2E green | as Phase 1 |
| R4 | A deliberately broken value while live (e.g. a readiness path that 404s) | Helm | Rollout fails, `--rollback-on-failure` restores the last revision, workflow red. **The service is down from the start of the rollout until the rollback is Ready** (up to the 5-minute timeout, then the pod start): `Recreate` stops the old pod first (*corrected in M16.2*) | `helm history` (failed + rollback), HTTPS 200 again afterwards |
| R5 | AR cleanup `keepCount 10 → 15` | Terraform, in place | Plan "1 to change", apply on merge | `gcloud artifacts repositories describe` |
| R6 | `avivops-left-running` threshold 3 h → 4 h (in the JSON) | Terraform, in place | Policy updated, same ID | `gcloud monitoring policies describe` |
| R7 | A new resource: cluster maintenance window (or a resource label) | Terraform, add/in place | Applied on merge | `gcloud container clusters describe` |
| R8 | A change that would replace the cluster (e.g. its location) | Terraform, negative | PR plan red (`prevent_destroy`); never mergeable | the red check |
| R9 | Drift: a label added in the console | Terraform | Next plan (or the weekly drift run) reports it; the next apply removes it | the plan output |
| R10 | Infra + app in one PR (e.g. a resource label in Terraform and a value in the chart) | Both | `infra-apply` runs before the Helm deploy in one workflow | the run's job order |

Cost: R2/R4 need the LB up (≈ $0.04/h); R3 one E2E (≈ $0.03). The rest is free.

---

## Testing strategy summary (Phase 2 additions)

See [02-architecture.md §7](02-architecture.md#7-testing-strategy-additions). Phase 1's suite (843 offline tests) keeps running; tests that covered `deploy.sh` and raw manifests are replaced, not dropped silently: each removed test's policy is either ported to the chart or listed as obsolete in the milestone plan.

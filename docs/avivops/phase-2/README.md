# AvivOps — Phase 2 documentation: GitOps-style backend deployment

> Step A (assessment and plan) · 2026-12-17 · **Status: complete 2027-01-02** (approved 2026-12-18). Decisions P1–P9 and the answers to Q1–Q3 below are approved; each milestone's Step B plan confirms the details against the live project.
> Phase 1 (M0–M10, complete 2026-12-15) is in [`../phase-1/`](../phase-1/README.md). Its documents were not changed, except a pointer to this folder.

| Document | Content |
|---|---|
| [01-assessment.md](01-assessment.md) | What Phase 1 left in place, every GCP and cluster resource and who created it, and the gap to Phase 2 |
| [02-architecture.md](02-architecture.md) | Proposed architecture, diagrams, decisions D14–D25, security, failure handling, what stays out of scope |
| [03-roadmap.md](03-roadmap.md) | Milestones M11–M17 with tasks, dependencies, acceptance criteria and tests; the representative-change test matrix; progress tracker |
| [04-manual-prerequisites.md](04-manual-prerequisites.md) | **Everything that stays manual**, why, and what you do by hand during Phase 2 (bootstrap apply, imports, adoption) |
| [05-m11-plan.md](05-m11-plan.md) | M11: tool versions, the verified live inventory, the differences from 01, the import IDs and the open questions for M12/M13 |
| [06-m12-plan.md](06-m12-plan.md) | M12: the Terraform bootstrap decisions (WIF pools, state bucket, CI identities and roles), checked against the current docs; what was applied and verified |
| [07-m13-plan.md](07-m13-plan.md) | M13: the Terraform production stack (20 imports, no resource changes): layout, the cluster draft-and-trim, guards, secrets, alert policies from JSON; what was imported and verified |
| [08-m14-plan.md](08-m14-plan.md) | M14: Terraform in CI (`infra.yml` plan/apply, the delete/replace guard, `infra` PR check, apply on merge before the deploy, weekly drift); first use of `github-planner` and `github-terraform` |
| [09-m15-plan.md](09-m15-plan.md) | M15: the Helm chart, offline: layout, values and their schema, the ported policy tests, the equivalence with `deploy/k8s/`, names shared with Terraform |
| [10-m16-plan.md](10-m16-plan.md) | M16: Helm in CI: the adoption of the live objects and the way back, the deploy command, `workload.sh` and the E2E on Helm, deploying only on app changes, what is removed |
| [11-m17-plan.md](11-m17-plan.md) | M17: the representative changes R1–R10 (order, PRs, cost, evidence), the live window, what the final runbook and README need, and what closes Phase 2 |

---

## The requirement (as received)

> **Phase 2: GitOps-style backend deployment automation.** Enable fully automated deployment and lifecycle management (updates, etc.) of the entire backend (GCP and Kubernetes resources) based on a declarative specification in GitHub, using standard tools (GitHub Actions, Terraform, Helm). All operations are triggered by changes in the manifests in GitHub, minimizing the need to manage anything manually via the GCP console (or CLI).
> 1. Terraform for the GKE cluster and related GCP resources
> 2. Helm for the backend workload itself
> 3. GitHub Actions to trigger both
> 4. Test representative configuration changes triggered by changes in the manifests in GitHub.
>
> Notes: image build + push remains as it is, but `deploy/deploy.sh` is replaced, and the GCP resources that were created manually are covered by automation. Document backend resources that need to be pre-configured manually (e.g. DNS domain) — automate as much as possible.

## Summary

### What we have (from Phase 1)
- A working, tested service on GKE Autopilot behind `https://api.avivops.com`, **paused by default** (no Ingress, 0 pods).
- Keyless CI/CD: `ci.yml` on PRs; `deploy.yml` on merge (CI → build → smoke test → push `:<sha12>` → `deploy/deploy.sh`); `e2e.yml` after every deploy. Workload Identity Federation, actions pinned by SHA, one concurrency group.
- In-cluster objects as plain YAML in `deploy/k8s/`, with offline policy tests. 843 offline tests in all.

### What is missing
- **Every GCP resource was created by hand** with `gcloud` or the console (cluster, Artifact Registry, secrets and their IAM, static IP, DNS record, WIF and the deploy service account, alert policies). Nothing describes them declaratively, nothing detects drift.
- The in-cluster deploy is an imperative script (`deploy.sh`) that **reads the paused/live state from the cluster** and keeps it, instead of applying a state declared in Git.

### Proposed approach (details in 02)
- **Terraform owns GCP, Helm owns the cluster, GitHub Actions triggers both.** No tool manages another tool's objects.
- Two Terraform roots: `infra/bootstrap/` (state bucket, CI identities; **you** apply it, rarely) and `infra/production/` (everything else; **CI** applies it on merge).
- **Adopt, don't recreate:** existing resources are imported into Terraform and adopted by Helm; the acceptance bar is "no changes".
- One pipeline on merge: **infra apply → build/push (unchanged) → `helm upgrade`** → E2E. `terraform plan` and `helm template` on every PR.
- **The paused/live state is declared in Git** (`live: false` in the Helm values). Resuming for a demo is a PR.

### Recommended order
M11 baseline & inventory → M12 Terraform bootstrap → M13 Terraform production stack (imports) → M14 Terraform in CI → M15 Helm chart (offline) → M16 Helm in CI (adoption + `deploy.sh` removed) → M17 representative changes, runbook and docs.
Same principle as Phase 1: **offline first, then a no-op against the real thing, then real changes.**

---

## Decisions (taken 2026-12-17, from the recommendations)

| # | Question | Decision | Where |
|---|---|---|---|
| P1 | Who owns the paused/live state? | **Git**: `live: true/false` in `deploy/helm/values-production.yaml`. E2E's temporary resume is the one documented, self-reverting exception | D22 |
| P2 | Image tag | Unchanged: **`<sha12>` of the merge commit**, built on every deploy, passed to Helm with `--set image.tag=…`; no bot commits to `main` | D23 |
| P3 | Who applies `infra/bootstrap`? | **You, from your laptop.** The CI identities can't create or widen themselves | D15 |
| P4 | Approval gate before `terraform apply` | **None besides the reviewed PR plan**, plus `prevent_destroy` / `deletion_protection` on what can't be lost (as Phase 1 decided for deploys) | D20 |
| P5 | Alert policies | **The JSON files in `deploy/monitoring/` stay the source**, loaded with `jsondecode` in Terraform; their offline tests keep working. Confirmed or revised in M13 Step B after a trial | D24 |
| P6 | Notification channel and budget | **Stay manual**, referenced by ID. The repository is public (the email address would be published) and the budget needs billing-account rights | D24, 04 |
| P7 | `terraform plan` on PRs | A **read-only planner service account** through WIF; the job always runs and finishes quickly when `infra/**` didn't change, so it can be a required check | D19, D20 |
| P8 | Staging environment | **None**, as in Phase 1. Terraform applies straight to production; P4's guards cover the risk | D25 |
| P9 | Naming | Milestones **M11–M17**, docs in `docs/avivops/phase-2/`, a pointer in `docs/PLAN.md` §16 | — |

## Questions answered (2026-12-18)

| # | Question | Needed by | Decision |
|---|---|---|---|
| Q1 | Run a weekly scheduled `terraform plan` to report drift (free, read-only)? | M14 | **Yes**: weekly, read-only, report only, never apply (`drift.yml`, M14.4) |
| Q2 | Exact Terraform and Helm versions | M11 | **The latest stable releases**, chosen and pinned in M11 (locally and in CI) |
| Q3 | Use the certificate-renewal live window (from about 2027-01-13, before 2027-01-28; *corrected in M17, was 2026-12-29*) for M16/M17's live tests? | M16 | **Yes, if the timing aligns**: one live window instead of two; otherwise separate windows |

## Tool versions (pinned, M11.1)

| Tool | Version | Installed with | Pinned where |
|---|---|---|---|
| Terraform | **1.17.3** | `brew install hashicorp/tap/terraform` (not in Homebrew core) + `brew pin terraform` | locally (brew); `required_version = "1.17.3"` in both roots (M12/M13); CI setup step (M14) |
| Helm | **4.3.3** | `brew install helm` + `brew pin helm` | locally (brew); CI's `lint-test` (`azure/setup-helm`, M15); a test keeps the two equal |
| Google provider `hashicorp/google` | **8.12.0** (latest on 2026-12-18) | `terraform init` | `version = "8.12.0"` (exact) + the committed `.terraform.lock.hcl` (`darwin_arm64`, `linux_amd64`) in `infra/bootstrap` (M12) and `infra/production` (M13) |

Upgrades are a normal PR that moves the local and CI versions together (04 §4).

## Not in Phase 2

Phase 1's docs use "Phase 2" loosely for the later product work in [02-architecture.md §9](../phase-1/02-architecture.md#9-phase-1-vs-future-extensions) (durable queue, database, multiple replicas, Gateway API instead of Ingress, Check Runs). **None of that is in this Phase 2.** The service, the image and the edge (Ingress + ManagedCertificate) stay as they are; only how they are described and deployed changes. Also out: Argo CD / Flux, a staging cluster, Terraform for GitHub settings, Binary Authorization.

## Current status (2027-01-02): Phase 2 complete
- ✅ Step A written (this folder) and approved: P1–P9 as written, Q1–Q3 answered above.
- ✅ **M11 Baseline & inventory** ([05-m11-plan.md](05-m11-plan.md)): Terraform 1.17.3 and Helm 4.3.3 installed and pinned; every resource in 01 §2 verified read-only (no differences in what exists, 15 settings/records corrected or added); 28 import IDs; **seven open questions for M12 Step B**, all undecided (the WIF pool design among them).
- ✅ **M12 Terraform bootstrap** ([06-m12-plan.md](06-m12-plan.md), [`infra/README.md`](../../../infra/README.md)): `infra/bootstrap/` applied by you; state in `gs://aviv-517610-tfstate/bootstrap/`; the WIF pool `github`, provider `github-actions` and `github-deployer` imported with no change; new identities `github-terraform` and `github-planner`, each with its own pool and provider (not yet used: M14); D20 amended (CI plans production only). Phase 1's deploy and E2E re-proven through the imported identity (2026-12-20).
- ✅ **M13 Terraform production stack** ([07-m13-plan.md](07-m13-plan.md), [`infra/README.md`](../../../infra/README.md)): `infra/production/` imported by you with **20 imported, 0 changed** (7 APIs, AR + cleanup policies, the Autopilot cluster, 3 secrets + their IAM, IP, A record, 3 alert policies from the JSON files); state in `gs://aviv-517610-tfstate/production/`; plan empty; no GCP resource modified.
- ✅ **M14 Terraform in CI** ([08-m14-plan.md](08-m14-plan.md), [`infra/README.md`](../../../infra/README.md)): `infra.yml` plans production on PRs (required check `infra / plan`) and applies it on merge before the deploy; a guard refuses any delete, replace or forget; `drift.yml` reports weekly. Both identities proven live (no missing role): `github-planner` on the PR, `github-terraform` on the merge, whose plan was *No changes*, so nothing was applied. Dependabot PRs do get an OIDC token (seen 2026-12-28).
- ✅ **M15 Helm chart** ([09-m15-plan.md](09-m15-plan.md), [chart README](../../../deploy/helm/avivops/README.md)): `deploy/helm/avivops/` and `values-production.yaml` (`live: false`) render exactly the objects in `deploy/k8s/`; policy, equivalence and cross-layer tests in `lint-test`. Not deployed from until M16. The merge's deploy (still `deploy.sh`) and E2E passed.
- ✅ **M16 Helm in CI** ([10-m16-plan.md](10-m16-plan.md)): deploys apply the state declared in Git with `helm upgrade`, only when the app or the chart changed; `workload.sh` and the E2E go through the release; `deploy.sh` and `deploy/k8s/` removed; the adoption rehearsed on a local cluster, then done live without recreating anything. The merge's deploy (revision 2) and E2E passed.
- ✅ **M17 Representative changes** ([11-m17-plan.md](11-m17-plan.md)): R1–R10 each proven through a PR in GitHub (R9: a console change, found by the drift run). Among them a forbidden change refused in CI, a broken deploy that Helm rolled back (down for 5 min 20 s) and a live window opened and closed by PR. The [runbook](../phase-1/runbook.md) covers Terraform and Helm.
- **Open dates**, all in the [runbook](../phase-1/runbook.md#dates): the certificate renewal in its own live window, from 2027-01-14 and before 2027-01-28; the E2E token before 2027-03-15.

## Git and session workflow
Unchanged from Phase 1: one branch and one PR per milestone (e.g. `avivops/m12-terraform-bootstrap`), one commit per subtask with tests passing, you merge, one new session per milestone, Step B (milestone plan) and Step C (subtask) approvals inside each milestone. Each milestone's Step B plan becomes `05-m11-plan.md`, `06-m12-plan.md`, … in this folder.

**Hand-off at the end of every milestone (as in Phase 1):** after the milestone's PR is open, the session ends with a short prompt to paste into the next milestone's new session. The prompt covers:
- what is merged, and a one-line summary of what this milestone built;
- the live state (paused or live) and any dated items, such as the certificate renewal from about 2027-01-13 (expiry 2027-01-28);
- which milestone to start, and the docs to read first, including this milestone's plan and its "carried forward" notes;
- the workflow: the branch name, the Step B plan to approve before any code, one subtask at a time with pytest + ruff, one commit and a short report per subtask, then wait for "continue";
- reminders specific to the next milestone (cost, manual steps, safety guards);
- the closing step: write the prompt for the milestone after it.

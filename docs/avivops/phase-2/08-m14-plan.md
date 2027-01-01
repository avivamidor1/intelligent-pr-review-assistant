# 08 — M14 plan (Step B): Terraform in CI

> Written 2026-12-21 · **Status: approved 2026-12-21, decisions 1–10 as written.** **Done 2026-12-22** ([PR 34](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/34), merged at `9d77b07`; M14.8's live results are at the end). What differs from the decisions is in the implementation notes.
> Branch: `avivops/m14-terraform-ci` (from `main` at `bcebee7`).
> **M14 changes workflows only.** `github-planner` and `github-terraform` authenticate for the first time. The first CI apply must be a no-op. Kept proportionate for a solo project, as M12.0b and M13 were.

## Goal
PRs show a production plan; merges apply it automatically, before the app deploy, and refuse any delete or replace; a weekly read-only plan reports drift. All of it through the two identities M12 created, with no change to their trust or roles unless a missing role fails closed (then a one-line bootstrap PR, planned and applied by you).

Acceptance (roadmap M14, adjusted in decision 8): a PR touching infrastructure shows a plan; a merge applies it; a planned delete/replace fails the job before any change (offline tests on plan JSON); the planner holds no write permission and can't read secret values (`testIamPermissions` with its own token); the first CI apply is a no-op.

## Starting point (checked 2026-12-21, read-only and free)
- `main` = `origin/main` = `bcebee7`; working tree clean; branch created.
- Workflows: `ci.yml` (`lint-test`, `image`; PR, dispatch, `workflow_call`), `deploy.yml` (push to `main` on app/`deploy/**` paths + dispatch; `ci` → `deploy`; concurrency `deploy-production`), `e2e.yml` (`workflow_run` after a successful `deploy`). No workflow uses `github-planner` or `github-terraform` yet.
- Environment `production`: one protection rule, deployment branches = `main` only. Ruleset `main`: required checks `lint-test`, `image`; no bypass actors.
- Dependabot: weekly `docker` and `github-actions` (grouped) PRs. PR #32 (`astral-sh/uv` 0.14.0, Dockerfile only) is open.
- `hashicorp/setup-terraform` latest release **v4.0.1** (2026-05-12) = commit `dfe3c3f87815947d99a8997f908cb6525fc44e9e`; v4 requires Node 24 (GitHub-hosted runners have it). Inputs: `terraform_version`, `terraform_wrapper` (default `true`), and HCP credentials (unused).
- Identities (from `infra/bootstrap/`): planner provider `…/workloadIdentityPools/github-planner/providers/github-planner` admits repository ID + `job_workflow_ref.startsWith('…/.github/workflows/infra.yml@')`; terraform provider `…/github-terraform/providers/github-terraform` admits repository ID + `ref == refs/heads/main` + `environment == production` + `job_workflow_ref == '…/infra.yml@refs/heads/main'`.

## Sources (checked 2026-12-21)
| # | Source | Finding |
|---|---|---|
| S1 | docs.github.com …/oidc-with-reusable-workflows; …/reference/security/oidc | *"The `workflow`, `ref`, and other attributes describe the caller workflow, while `job_workflow_ref` refers to the called workflow"*; example `…/oidc.yml@refs/heads/main`. **Not stated:** which ref follows `@` for a *local* call (`./.github/workflows/infra.yml`) |
| S2 | docs.github.com …/reusing-workflow-configurations; …/reuse-workflows | A job that calls a reusable workflow may only use `name, uses, with, secrets, strategy, needs, if, concurrency, permissions, cache-mode`: **no `environment`**, so `environment: production` must sit on the called job. *"permissions can only be maintained or reduced—not elevated—throughout the chain"*; up to 10 levels. The `github` context (incl. `github.event`) is the caller's |
| S3 | docs.github.com troubleshooting-dependabot-on-github-actions; events-that-trigger-workflows | Dependabot PR runs get a read-only `GITHUB_TOKEN`; they are *"treated as though they are from a forked repository"*; only Dependabot secrets. Fork PRs: read-only token, no secrets. **Not stated anywhere I found:** whether `id-token: write` is honoured for Dependabot or fork PRs |
| S4 | same pages | Scheduled workflows run on the default branch only; in a public repository they are disabled after 60 days without repository activity; notifications go to whoever last changed the cron line |
| S5 | docs.cloud.google.com Secret Manager `secrets.testIamPermissions`; Resource Manager v3 `projects.testIamPermissions`; Storage `buckets/…/iam/testPermissions` | POST `…/v1/projects/*/secrets/*:testIamPermissions` and `…/v3/projects/*:testIamPermissions` with `{"permissions": [...]}`; GET `storage/v1/b/BUCKET/iam/testPermissions?permissions=…` (*"Permissions are not required for using this method"*). Secret Manager's note: *"designed to be used for building permission-aware UIs … may 'fail open'"* |
| S6 | `hashicorp/setup-terraform` v4.0.1 `action.yml` and release notes | inputs above; the wrapper rewrites stdout and exit codes, so it is turned off |

S1's open point and the check-run names are confirmed by the first live runs (M14.5, M14.8); S3's open point by the first Dependabot run after the merge (decision 6). Each fails closed if it turns out differently.

---

## Decisions (approved 2026-12-21)

### Decision 1 — `infra.yml`: one reusable workflow, two jobs
`on: workflow_call` with inputs `mode` (`plan` | `apply`, required) and `drift` (boolean, default `false`). Two jobs, so each identity, permission set and environment is explicit and testable:

| Job | Runs when | Identity | Environment | Permissions |
|---|---|---|---|---|
| `plan` | `inputs.mode == 'plan'` | `github-planner` | none | `contents: read`, `id-token: write` |
| `apply` | `inputs.mode == 'apply'` | `github-terraform` | **`production`** (S2: it can't be set by the caller) | `contents: read`, `id-token: write` |

Common to both: checkout (`persist-credentials: false`, full history for the path diff), `setup-terraform@dfe3c3f8… # v4.0.1` with `terraform_version: 1.17.3` and `terraform_wrapper: false`; `TF_IN_AUTOMATION=1`, `TF_INPUT=0`, `TF_PLUGIN_CACHE_DIR` (one provider download serves both roots); every `init` with `-lockfile=readonly`; `google-github-actions/auth` (already pinned in `deploy.yml`) with the job's provider and service account as literal `env` values, as `deploy.yml` does.

**`plan` job, in order:**
1. **Changed?** (decision 2). Always: `terraform fmt -check -recursive -diff infra`.
2. If changed: `init -backend=false` + `validate` in **both** roots.
3. If changed: auth as `github-planner` → `init` (production) → `terraform plan -lock=false -detailed-exitcode -out=tfplan` → the plan guard and the summary (decision 4) → the read-only proof (decision 7).
4. With `drift: true`: always plans (no path check) and fails on exit code 2 (any change), decision 5.

**`apply` job:** auth as `github-terraform` → `init` → `terraform plan -lock-timeout=120s -detailed-exitcode -out=tfplan` (takes the state lock) → exit 0: *"No changes"* in the summary, **no `apply` call**; exit 2: the plan guard → `terraform apply -lock-timeout=120s tfplan` (the saved plan only, never `-auto-approve` on a fresh plan).

Never: plan files uploaded as artifacts (they can hold values), `terraform output`, `TF_LOG`, `show -json` printed to the log.

*Alternative:* one job whose steps branch on `mode` (shorter file, but the environment and identity would have to be expressions; an empty `environment` expression's behaviour isn't documented).

### Decision 2 — What counts as an infrastructure change
One list, in one small script `infra/changed.sh BASE HEAD` (exit 0 = changed), used by `infra.yml`'s `plan` job (PRs) and `deploy.yml`'s `changes` job (merges):
- `infra/**` (both roots: a bootstrap-only PR also validates both and plans production, a harmless no-op);
- **`deploy/monitoring/**`**: `monitoring.tf` reads the alert JSON files, so an edit there is an infrastructure change (R6 depends on it);
- `.github/workflows/infra.yml`: a change to the workflow itself is planned and, on merge, applied. **This is how M14's own merge performs the first CI apply** (a no-op).

`BASE`: the PR's `base.sha` or the push's `before`; `workflow_dispatch` (no diff) and `drift` count as changed. `deploy.yml`'s triggers gain `infra/**` and `.github/workflows/infra.yml` (`deploy/**` already covers the alert files).
*Your brief said "`infra/**`"; the two additions are what make R6 and the first no-op apply work.* Tested offline on a throwaway git repository.

### Decision 3 — `ci.yml`: job `infra` calls `infra.yml` in plan mode
- `infra: uses: ./.github/workflows/infra.yml`, `with: {mode: plan}`, `permissions: {contents: read, id-token: write}`. The required check will most likely be named **`infra / plan`** (GitHub's caller / called display; not documented, S1–S2): the exact name is read from the PR's checks in M14.5 before you add it (M14.6).
- **`deploy.yml` calls `ci.yml`**, so its `ci` job must grant `id-token: write` too (S2: a nested job can't get more than its caller). Inside `deploy.yml` the event is `push`, so the `plan` job only runs `fmt` there (seconds); no token is minted. `lint-test` and `image` keep `contents: read` only.
- Unchanged PRs: checkout + `fmt` ≈ 15 s. Changed PRs: + validate both roots + plan ≈ 1–2 min.
- Phase 1's test *"CI needs no cloud access"* becomes: no job of `ci.yml` other than the `infra` call gets `id-token`, and `ci.yml` itself still contains no `gcloud`, `kubectl`, `secrets.` or paid-API names.

### Decision 4 — The plan guard: `infra/check_plan.py`
Python 3, standard library only, run as `terraform show -json tfplan | python3 infra/check_plan.py` (the runner's own `python3`; no `uv` needed):
- **Allow-list of actions per resource change:** `["no-op"]`, `["read"]`, `["create"]`, `["update"]`. **Anything else fails**: `["delete"]` (a removed block, which `prevent_destroy` doesn't cover), both replace orders (`["delete","create"]`, `["create","delete"]`), `["forget"]` (a `removed` block with `destroy = false`; state removal stays a local, deliberate step). Also fails if the plan JSON says `errored` or not `applyable`.
- **Runs on every plan**, not only before the apply: a PR that would delete or replace something is **red on the PR** (R8), not only on merge.
- Writes the job summary: counts per action, then one line per resource (`address`, actions; `importing` if set) and the addresses in `resource_drift`. **Addresses and actions only, never attribute values.**
- *Deviation from the roadmap's "`jq`":* Python so the refusal logic is tested offline on small plan-JSON fixtures (delete, both replaces, forget, errored, and the allowed cases) without `jq` on the laptop.

### Decision 5 — `drift.yml`: weekly, read-only, report only
- `schedule: cron: "17 6 * * 1"` (Mondays 06:17 UTC) + `workflow_dispatch`; one job `drift: uses: ./.github/workflows/infra.yml`, `with: {mode: plan, drift: true}`, `permissions: {contents: read, id-token: write}`.
- Plans as `github-planner` with `-lock=false`; **fails on any planned change** (exit code 2) or a guard failure; the summary lists what drifted. **Never applies.** GitHub's failure email goes to you (the cron's author, S4).
- Limit (S4): GitHub disables it after 60 days without repository activity; noted in `infra/README.md`.

### Decision 6 — Fork and Dependabot PRs (no OIDC token expected)
S3 doesn't say whether `id-token: write` works for Dependabot or fork PRs; both are treated as forks, so I expect **no token**.
- The `plan` job logs `OIDC token available: yes|no` on every run (it checks only that `ACTIONS_ID_TOKEN_REQUEST_URL` is set; never prints it). **This confirms Dependabot's behaviour on its next PR after the merge** (e.g. #32 once rebased), whatever paths it touches.
- If there is **no token** and the PR is **from Dependabot or a fork**: `fmt` + `validate` still run; the plan is skipped with a notice (*"no OIDC token: the merge re-plans with the guard"*); the check stays green, so Dependabot's action bumps (which edit `infra.yml`) aren't blocked. **Any other run without a token fails** (no silent skip).
- If Dependabot *does* get a token, its PRs are planned like any other (read-only identity; nothing to change).
- *Alternative:* no special case (a Dependabot bump of `setup-terraform` would then be red and need a manual re-run or merge by you).

### Decision 7 — The planner is read-only: `testIamPermissions` with its own token (06 decision 13)
A step in the `plan` job, right after the planner authenticates (PR plans and drift runs; < 1 s, free), with the access token from the auth step:
- **each of the 3 secrets:** `secretmanager.versions.access`, `secretmanager.versions.add` → must come back empty;
- **the project (v3):** a short list of write permissions, one per managed service (`container.clusters.update`, `compute.globalAddresses.delete`, `dns.resourceRecordSets.update`, `monitoring.alertPolicies.update`, `secretmanager.secrets.setIamPolicy`, `serviceusage.services.disable`, `artifactregistry.repositories.update`, `resourcemanager.projects.setIamPolicy`) → must be empty;
- **the state bucket:** `storage.objects.create`, `storage.objects.delete` → must be empty.

Any permission returned fails the job. It is a **regression guard on top of** M12's proof from the role definitions, not a replacement: Google says the API may "fail open" (S5). Only permission names are logged.
*This replaces the roadmap's "an apply attempt with the planner fails":* an apply attempt needs a change to apply; this proves the same without one.

### Decision 8 — `deploy.yml`: changes → infra-apply → deploy
```
ci ─────────────┐
changes ─► infra-apply (if changes.infra) ─► deploy (as today)
```
- `changes` (`contents: read`, full history): `infra/changed.sh "$before" "$sha"`; on `workflow_dispatch` → `infra = true` (a manual run re-applies `main`: a no-op unless something drifted, and then the reviewed code wins). Output `infra`.
- `infra-apply`: `needs: [ci, changes]`, `if: needs.changes.outputs.infra == 'true'`, `uses: ./.github/workflows/infra.yml`, `with: {mode: apply}`, `permissions: {contents: read, id-token: write}`.
- `deploy`: unchanged steps; `needs: [ci, infra-apply]`, `if: ${{ !cancelled() && needs.ci.result == 'success' && (needs.infra-apply.result == 'success' || needs.infra-apply.result == 'skipped') }}`. A failed apply stops the app deploy (02 §6).
- **The app deploy still runs on every `deploy.yml` run, as today** (Phase 1 already deploys on `deploy/**`, which includes the alert files). So an infrastructure-only merge also rebuilds, redeploys (paused path) and triggers the E2E (≈ $0.02). D20's "deploy only if the app changed" is **deferred to M16**, where Helm makes it natural; gating only the deploy job now would not stop the E2E (it follows any successful run). *Alternative:* an `app` output now, plus a `workflow_run` filter in `e2e.yml`: more moving parts for a rare case.
- Concurrency unchanged (`deploy-production`): the apply is serialised with deploys and E2E runs.

### Decision 9 — First authentication, order and missing roles
1. **M14.5:** the M14 PR changes `infra.yml` → its `infra` check **is the planner's first real use**: plan (expected **No changes**), the guard, the read-only proof. A missing role fails closed: I name the permission from the error, you open a one-line bootstrap PR, plan and apply it locally, and we re-run the check.
2. **M14.8:** your merge → `deploy.yml` (`infra.yml` changed) → `infra-apply` = **`github-terraform`'s first use**: plan with the lock, expected **exit 0 → no `apply` call**: the first CI apply is a no-op by construction. A missing role (or S1's ref not being `refs/heads/main`) fails closed **before** the app deploy; fix in bootstrap, then re-run the workflow.
3. **The rest of that run:** `deploy` (paused path) and the E2E (≈ $0.02, as M12.5). I then check read-only that the workload is `paused`, no forwarding rules, `avivops-ip` `RESERVED`, and a local `terraform plan -lock=false` is empty.
4. **drift.yml** dispatched once by you (free) after the merge.

### Decision 10 — Tests (`test_workflows.py`, new `test_infra_ci.py`)
Essentials only:
- `infra.yml`: `workflow_call` only, inputs as above; `plan` job: planner provider/SA, no environment, `-lock=false` on every plan, never `apply`; `apply` job: terraform provider/SA, `environment: production`, the guard before `apply`, applies only `tfplan`; both: `-lockfile=readonly` on every `init`, `setup-terraform` pinned with `terraform_version` equal to both roots' `required_version`, wrapper off; no `upload-artifact`, no `terraform output`.
- The OIDC map updated: the only `id-token` holders are deploy/e2e's jobs, `infra.yml`'s two jobs, and the callers `ci.yml:infra`, `deploy.yml:ci`, `deploy.yml:infra-apply`, `drift.yml:drift`; the planner's provider is never used in a job with an environment, the terraform provider only in `production`.
- `deploy.yml`: triggers = today's + `infra/**` + `infra.yml`; `deploy` needs `ci` and `infra-apply` with the condition above; `infra-apply` needs `changes`.
- `drift.yml`: schedule + dispatch only, `mode: plan`, `drift: true`.
- `check_plan.py` on fixtures; `changed.sh` on a temporary git repository (the three path groups, an unrelated path, dispatch).

---

## Subtasks (in order)

| # | Who | Subtask | Output |
|---|---|---|---|
| **M14.0** | me | Commit this plan (with your decisions recorded). | this file |
| **M14.1** | me | `infra/check_plan.py`, `infra/changed.sh` and their tests (decisions 2, 4). | scripts, tests |
| **M14.2** | me | `infra.yml` (decisions 1, 6, 7) and `ci.yml`'s `infra` job (decision 3); workflow tests. `actionlint` if installed, else noted. | workflows, tests |
| **M14.3** | me | `deploy.yml`: triggers, `changes`, `infra-apply`, `deploy`'s new condition; `ci` call's `id-token` (decision 8); tests. | workflow, tests |
| **M14.4** | me | `drift.yml` (decision 5); tests. | workflow, tests |
| **M14.5** | me, then **you** if a role is missing | Push the branch, open the PR (no merge). Read the run: OIDC available, planner auth, **plan = No changes**, guard, read-only proof, the check's exact name. Missing role → your bootstrap PR, then re-run. | the PR's green `infra` check |
| **M14.6** | **you** | Ruleset `main`: add the `infra` check (exact name from M14.5) as required. | ruleset |
| **M14.7** | me | Docs: `infra/README.md` (CI flow replaces "Changing production (you, until M14)"; drift; Dependabot; the 60-day limit), 02 D20 (decisions 2, 4, 8 noted as amendments), 03 M14 as built, README status/table, 04 if anything manual changed. PR-readiness: pytest, ruff, `fmt`/`validate` both roots, personal-data grep on the diff. Push; the M15 hand-off prompt. | docs, PR ready |
| **M14.8** | **you**, then me | Merge. I verify read-only (decision 9 steps 2–3); you dispatch `drift.yml` once. Results go into the hand-off prompt and are written into this file as M15's first commit. | live proof |

After each code subtask: `uv run pytest`, `uv run ruff check .`, one commit, a short report, then I wait for your "continue".

## Acceptance criteria
- The M14 PR shows a production plan from `github-planner` (**No changes**), the guard passed, the read-only proof empty, and it's green.
- Offline: a plan with delete, replace or forget fails the guard; every `init` is `-lockfile=readonly`; every planner plan is `-lock=false`; the apply applies only the saved plan.
- On merge: `infra-apply` runs as `github-terraform` in `production`, **plans no changes and applies nothing**, then the app deploy and the E2E pass; the workload ends `paused`.
- `drift.yml` dispatched once: green, no drift.
- `infra` is a required check; unchanged PRs pass it in seconds.
- No secret value, email address or notification-channel detail (beyond its ID) in workflows, logs, summaries or docs.

## Cost
PR plans, drift runs and `testIamPermissions`: free (API reads; public-repository runners). The merge's deploy + E2E: ≈ $0.02 (≈ 10 min of LB + pod, two simple-path reviews), as M12.5. Every later infrastructure-only merge costs the same E2E until M16 (decision 8).

## Risks
- **A role is missing** (likely somewhere): fails closed; a one-line bootstrap PR. Insufficient is safe; excessive isn't.
- **`job_workflow_ref` for a local call isn't `…@refs/heads/main`** (S1 not explicit): the merge's apply fails before the app deploy; the provider condition is then fixed in bootstrap (your plan/apply) and the run re-run. The planner's `startsWith` condition doesn't depend on it, so the PR run can't reveal it; only the merge proves it.
- **Dependabot gets no token**: handled (decision 6). **Gets one**: plans read-only, harmless.
- **The required check name differs** from `infra / plan`: read from the PR before you set it.
- **The nested `id-token` permission** on `deploy.yml:ci`: needed by S2; no token is minted there (the plan step doesn't run on `push`).
- **A stale saved plan** (you apply locally while CI runs): `terraform apply` refuses a stale plan; re-run.
- **Lock left behind** after a cancelled apply: `terraform force-unlock` (runbook, M17).

## Out of scope
The Helm chart and `deploy.sh`'s replacement (M15/M16); app-change gating of the deploy (M16); any change to the resources (R5–R7, M17); planning bootstrap in CI (D20 as amended); PR comments with the plan (job summary only); a reviewer gate on `production` (P4); 5b and the E2E `restore` gap (06, carried forward); the certificate-renewal window (from 2026-12-29).

---

## Implementation notes

### M14.1: the plan guard and the change detector (me, 2026-12-21)
- `infra/check_plan.py` (stdlib only): allow-list `no-op`/`read`/`create`/`update`; refuses delete, replace (both orders), forget and any other combination, and an `errored` plan; `::error::` annotation per refusal, exit 1. Summary: counts per action, a row per resource that isn't a plain no-op (imports marked), the drift addresses. **One change from decision 4:** `applyable` is not checked. Terraform reports a plan with no changes as not applyable, which is exactly the no-op case CI must pass; `terraform apply` itself refuses a plan that can't be applied.
- `infra/changed.sh BASE HEAD`: the three path groups of decision 2, anchored; an empty or all-zero base counts as changed; a git error is exit 2 (never read as "no change").
- `tests/avivops/test_infra_ci.py`: 27 tests (fixture plans; a throwaway git repository for `changed.sh`). **Mutation check:** 10 mutations (delete allowed, replace mislabelled, `errored` ignored, exit 0 always, values in the summary, each path group dropped, the regex unanchored, a git error read as "no", the zero-base rule): each fails a test.

### M14.2: `infra.yml` and the `infra` check (me, 2026-12-21)
- `.github/workflows/infra.yml` as decision 1: `plan` job (`if: inputs.mode != 'apply'`, so a mistyped mode fails its first step instead of skipping both jobs and passing) and `apply` job (`production`). `defaults.run.shell: bash` (GitHub then adds `-o pipefail`, so a failed `terraform show` isn't hidden by the pipe into the guard). The plugin cache is set up in the validate step (the only place both roots download the provider). The plan job's summary says "format checked only" when nothing changed. `google-github-actions/auth` uses the same pin as `deploy.yml`/`e2e.yml` (v3.0.0; v3.1.0 exists, left to Dependabot's grouped update).
- `ci.yml`: the `infra` job (`uses: infra.yml`, `mode: plan`). **`deploy.yml`'s `ci` call got `id-token: write` in this subtask** (not M14.3): without it, every commit between here and M14.3 would have a `deploy.yml` whose nested job asks for more than its caller grants.
- Tests: `test_workflows.py`'s Phase 1 rule "CI has no cloud access" now reads "only `ci.yml:infra` may, through `infra.yml`"; the OIDC map lists the jobs in `production`, the planner's job without an environment, and the two caller jobs. `test_infra_ci.py` +14 tests on `infra.yml`, including `bash -n` on every `run:` block (**`actionlint` and `shellcheck` are not installed**, so nothing stronger was run). **Mutation check:** 15 mutations (plan with a lock, no environment, apply without a change, the planner on the terraform provider, `init` without `-lockfile=readonly`, another Terraform version, the wrapper on, a silent skip without a token, no drift verdict, one secret only in the proof, a mistyped mode skipping, the guard bypassed, `-auto-approve` on a fresh plan, a git error read as "no change", `ci.yml:infra` without `id-token`): each fails a test.

### M14.3: `deploy.yml` (me, 2026-12-21)
- Triggers + `infra/**`, `.github/workflows/infra.yml`; `changes` (full history; `infra/changed.sh "$before" "$GITHUB_SHA"`, a manual run counts as changed, a git error fails); `infra-apply` (`needs: [ci, changes]`, only if changed, `infra.yml` `mode: apply`).
- **One change from decision 8:** `deploy` needs `[ci, changes, infra-apply]` and requires `changes` to have **succeeded**. With only `[ci, infra-apply]`, a failed `changes` job would skip `infra-apply`, and "skipped" would let the deploy through without the infrastructure applied.
- Tests: the trigger set, the job order and the exact `deploy` condition, `infra-apply` among the OIDC callers. **Mutation check:** 8 mutations (no `infra/**` trigger, apply without a change, a failed `changes` ignored, a skipped apply blocking the deploy, `mode: plan`, apply not waiting for CI, a git error read as "no", no `id-token` for the apply): each fails a test. `bash -n` on the `changes` step: OK.

### M14.4: `drift.yml` (me, 2026-12-22)
- As decision 5: Mondays 06:17 UTC + `workflow_dispatch`; one job calling `infra.yml` with `mode: plan`, `drift: true`. Nothing else in the file; the read-only identity, the plan and the failure on any change are `infra.yml`'s.
- Tests: weekly or manual only, plan mode with the drift switch, `drift.yml:drift` among the OIDC callers, and **`deploy.yml:infra-apply` is the only job in any workflow that calls `infra.yml` in another mode than `plan`**. **Mutation check:** 5 mutations (apply mode, the switch off, daily, on PRs, no `id-token`): each fails a test.

### M14.5: the planner's first run (me, 2026-12-22)
- [Run 51025295976](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51025295976), check **`infra / plan`**, 19 s, green: `infra changed: yes`; OIDC token available; login as `github-planner`; both roots valid; the read-only proof empty for the 3 secrets, the project and the bucket; all 20 resources and the zone read; **No changes**; the guard passed. **No role was missing**, so no bootstrap PR. `infra / apply` shows as skipped on PRs, as intended.
- The nested `id-token` grant (decision 3) was accepted by GitHub. S1's open point (the ref in `job_workflow_ref`) is still open: only the merge proves it.
- The public log was searched for tokens, keys and email addresses: only the two CI service-account names.

### M14.6: ruleset (you, 2026-12-22)
- `infra / plan` added to `main`'s required checks next to `lint-test` and `image`; read back with the API: active, no bypass actors. PRs opened before M14 (Dependabot's #32) need a rebase to get the check.

### M14.7: the positive control and the docs (me, 2026-12-22)
- **Change to decision 7, approved by you:** on each secret the proof now also asks for `secretmanager.secrets.get`, which the planner holds, and requires exactly that one back. Google answers with an empty list for a secret that doesn't exist (S5), so "nothing granted" alone would also have passed for a wrong name. New test: the step's own script runs against a fake `curl` (5 cases). 4 mutations, each caught.
- Docs: `infra/README.md` (changing production through a PR, the guard, drift, limits), 02 D20 as built, 03, 04 N-3/N-4, README.

### M14.8: the merge (you, then me read-only, 2026-12-22)
| Run | Result |
|---|---|
| [deploy 51043990910](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51043990910) (push, `9d77b07a6b00`) | success. `infra-apply` = `github-terraform`'s first login, at the first try, **no missing role**; plan = **No changes**, so the apply step was skipped and the production state wasn't rewritten (serial 2, 20 resources). Then the app deploy, on the paused path |
| [e2e 51044693071](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51044693071) (`workflow_run`) | success; `restore` put the pause back: 0 replicas, no load balancer parts, `avivops-ip` `RESERVED` |
| [drift 51044133615](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51044133615) (dispatched by you) | success, **No changes** |

- **S1 settled:** the login passed the provider's exact condition, so for a local call `job_workflow_ref` is `…/infra.yml@refs/heads/main`.
- **Still open (S3):** whether Dependabot PRs get an OIDC token. Read "OIDC token available" in the `infra / plan` log of its next PR; #32 needs a rebase to get the new required check. Both outcomes are handled (decision 6). *Update 2026-12-24 (M17.2):* Dependabot didn't react to the rebase request on #32, so this is still open; the next Dependabot PR answers it. **Answered 2027-01-01: yes.** Dependabot's #43 (2026-12-28) logged *OIDC token available: yes* and was planned as `github-planner`: *No changes* ([run 52250211631](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/52250211631)).

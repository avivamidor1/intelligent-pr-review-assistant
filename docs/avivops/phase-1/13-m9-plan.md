# 13 — M9 plan (Step B): E2E tests

> Written 2026-12-15 · **Status: done 2026-12-15** (M9.0–M9.7b). The first CI E2E run failed safely at the resume check (fixed in M9.7a, PR #24); the M9.7a merge's deploy failed on a smoke-test race (fixed in M9.7b with three more hardening fixes, PR #25); the M9.7b merge's deploy and automatic E2E then **passed end to end**. The cancelled-run test of `restore` was skipped (your choice). Approved 2026-12-15, decisions 1–9 as written (including the automatic run after every successful deploy). Two notes from the approval: (1) the HTTPS `/healthz` wait after a resume must be generous, at least ~10 minutes, so a slow Ingress cold start isn't a false failure (decision 3 uses 15 min); (2) the docs remind about the token's 90-day expiry (M9.6: `deploy/k8s/README.md` and the checklist).
> Branch: `avivops/m9-e2e` (from `main` at `1a06f28`).

## Goal
An automated test proves that the deployed system reviews a real pull request: GitHub → `https://api.avivops.com` → GKE → Anthropic → one AvivOps comment, updated in place on the next push. It runs in GitHub Actions on demand and after every successful deploy, never on ordinary PRs. It **finds the workload paused or live and leaves it the same way**, and its cleanup (the test PR and branch, and the pause) always runs.

Deliverables: an E2E runner with offline tests; a small `deploy/workload.sh` (status / resume / pause) with offline tests; `.github/workflows/e2e.yml`; a fine-grained token and a widened WIF condition (yours, guided); a recorded pre-merge run from your laptop and the first runs in Actions; updated docs.

## Starting point (checked 2026-12-15, read-only)
- `main` = `origin/main` = `1a06f28` (Dependabot's uv 0.13.15 bump, merged after M8.8). Working tree clean. Its `deploy.yml` run succeeded, so the cluster's template now names `…/avivops:1a06f28d3ca1`, and the workload is **paused**.
- 741 offline tests, `ruff check .` clean on `main` (re-run before M9.1).
- Test repository `avivamidor1/avivops-sandbox` (ID `1495155491`): **private**, default branch `main`, no `.github/` (so no Actions minutes are used there). Branches `m4-e2e`, `m5-container-e2e`, `test-pr` (PR #1 still open) are older manual work; the E2E never touches them.
- The App's client ID `Iv23linHMZIiCHxJJEho` and the allowlist (`244378688`) are already committed, non-secret, in `30-deployment.yaml`.
- `avivops.github_http.send` (retries, rate limits, `api.github.com` only, never logs headers) works with any bearer token, and `avivops.render.parse_marker` reads our marker. The E2E reuses both, so the marker format stays defined in one place.
- WIF condition today admits only `deploy.yml` on `main` in `production` (M8.4).

## Decisions (for your approval)

1. **The E2E runner is a Python script in `tests/e2e/`, not a pytest test.** `tests/e2e/run_e2e.py` (not named `test_*`, so `pytest` never collects it and no ordinary test run can make a paid call). Its logic is split into small functions that take an `httpx` client, so `tests/e2e/test_run_e2e.py` tests them **offline** with `httpx.MockTransport` in every CI run. Configuration from the environment: `E2E_GITHUB_TOKEN` (or `E2E_GITHUB_TOKEN_FILE` for laptop runs), `E2E_REPO`, `E2E_APP_CLIENT_ID`, `AVIVOPS_URL`, timeouts. It's not under `src/`, so it doesn't ship in the image.

2. **What one run does** (roadmap M9.1 + M9.3), in order:
   1. **Preflight (free):** `GET /healthz` → 200 `{"status":"ok"}`; unsigned `POST /webhooks/github` → 401; the token can read the test repository. Any failure stops before anything is created.
   2. **Sweep leftovers:** branches named `avivops-e2e/*` older than 1 hour (from a run that died before its cleanup): close their open PRs and delete the branches. Nothing outside that prefix is touched.
   3. **Open:** branch `avivops-e2e/<UTC time>-<run id>` from the sandbox's `main`, one commit adding `e2e/<same>.md` (a few lines of docs, so the engine takes the **simple path**, the cheapest run), a **non-draft** PR (drafts are skipped by design).
   4. **Wait for the review** (poll every 5 s, up to 5 min): exactly one comment authored by our App (`performed_via_github_app.client_id` = the App's client ID, the same check the service uses) whose marker names the head SHA. Fail at once on a `state=failed` marker; fail on the fallback or degraded notice (the point is to prove the full loop, Anthropic included).
   5. **Push a second commit** (edit the file), then wait again: the **same comment ID**, now with the new SHA, still exactly one AvivOps comment.
   6. **Cleanup, always** (`try/finally`, each step attempted on its own): close the PR, delete the branch. A cleanup failure makes the run fail even if the test passed. The closed PR stays in the sandbox as a record (GitHub can't delete PRs).
   7. **Report:** PR and comment links, time to the first review and to the update, the deployed image tag; to stdout and the Actions job summary. Never the token; never comment text beyond the marker.

3. **`e2e.yml` keeps the paused or live state, like `deploy.sh`** (the decision you asked for). Three jobs, all in environment `production`:
   - **`state`** (read-only): WIF auth → GKE credentials → `deploy/workload.sh status` → output `paused` / `live` / other. Anything other than those two (a short break, no Deployment) fails the run before anything changes.
   - **`e2e`** (needs `state`): if paused, `deploy/workload.sh resume` (apply `60-ingress.yaml`, scale to 1, `rollout status`, then wait for HTTPS `/healthz` 200, up to 15 min; it took ~5½ min in M7). Then the runner. If live, straight to the runner.
   - **`restore`** (needs both, `if: always()`, runs when `state` succeeded): if the state was `paused`, `deploy/workload.sh pause` (delete the Ingress, scale to 0) and check that no forwarding rule is left. It's a **separate job** rather than a final step so it also runs when the `e2e` job fails, times out or is cancelled. If it was live, nothing changes.

   *Alternative, not recommended:* `e2e.yml` doesn't touch the workload; it fails (or skips, after a deploy) unless you resumed by hand. That needs no WIF change, but after-deploy runs would almost never happen and forgetting to pause costs ~$0.6/day.

4. **`deploy/workload.sh status|resume|pause [--dry-run]`.** The README's pause and resume command pairs as a script, so the workflow and you run the same tested code (offline tests with the fake `kubectl`/`curl` harness from `test_deploy_script.py`). `resume` refuses when the Deployment doesn't exist (that's `deploy.sh`'s job); `pause` deletes the Ingress first, as today; `--dry-run` = server dry run. `deploy.sh` is unchanged. The README then points to the script, keeping the raw commands as the reference.

5. **Triggers: `workflow_dispatch` and after every successful deploy** (`workflow_run` on `deploy`, `completed`, branch `main`; the jobs run only if the deploy succeeded). Never on `pull_request`, so ordinary PRs stay free. A deploy happens only on merges that change the image or manifests (docs-only merges don't), so after-deploy runs are a few per month (Dependabot merges included), about ₪0.1 each. *Alternative:* dispatch only (you run it when you want). Your call; I recommend after-deploy, since that's when a broken deploy is worth catching.
   - `workflow_run` and `workflow_dispatch` both run `main`'s copy of `e2e.yml`, so the WIF `ref == refs/heads/main` and the environment's branch policy still hold. I'll confirm the `workflow_run` OIDC claims against GitHub's docs in M9.4.

6. **Concurrency:** `e2e.yml` joins the group `deploy-production` (`cancel-in-progress: false`), so an E2E never overlaps a deploy (both read the workload's state once at their start). Side effect: a manual E2E dispatched while a deploy is *waiting* would replace that waiting deploy (GitHub keeps one pending run per group); I'll check the current concurrency docs in M9.4 and note it. Rule for us, as in M8: no manual pause/resume while either runs.

7. **The token (G8), as a `production` environment secret (A2 refined).** Fine-grained PAT, resource owner `avivamidor1`, **only** `avivops-sandbox`; Contents: read and write, Pull requests: read and write (Metadata: read is added automatically); nothing else; 90-day expiry. Stored as the environment secret `E2E_GITHUB_TOKEN` in `production` rather than a repository secret: only jobs on `main` in that environment can read it, and `ci.yml` never sees it. Passed to the runner through `env:`, never interpolated into a script. Kept locally only if you want laptop runs (`~/.avivops/e2e_token`, `chmod 600`).

8. **Google access: reuse `github-deployer`, widen the provider's condition** (yours, free, M9.3). New condition: the same repository ID, `refs/heads/main` and environment `production`, and `workflow_ref` starting with **either** `…/deploy.yml@` or `…/e2e.yml@`. The E2E jobs need only `container.developer` (scale, Ingress, read). *Narrower, not taken now:* a separate `github-e2e` service account without the Artifact Registry writer role; it would remove only the push right, since `container.developer` is project-wide anyway. M10 hardening can split it with the namespace RBAC item.

9. **Pre-merge verification from your laptop**, because `e2e.yml` can only authenticate on `main`: (a) `workload.sh status` and `resume --dry-run` (free, read-only/server dry run); (b) **you** resume with `workload.sh resume`, run `run_e2e.py` with the token from a file, then `workload.sh pause` (paid, ≈ $0.03). After the merge: the merge touches `deploy/`, so it triggers a paused-path deploy and then **the first automatic E2E run** (≈ $0.03); then one `workflow_dispatch` run cancelled during the E2E step, to prove `restore` still pauses (≈ $0.03). Results in a small docs-only follow-up PR, as in M8.

## Subtasks (in order)

| # | Who | Subtask | Files / output | Depends on |
|---|---|---|---|---|
| **M9.0** | me | Commit this plan. | `13-m9-plan.md` | your approval |
| **M9.1** | me | **E2E runner** (decisions 1–2) + offline tests: preflight, sweep (prefix and age only), open, wait (author check, marker SHA, failed/fallback/degraded, timeout), second push → same comment, exactly one comment, cleanup on every failure path, no token in output. | `tests/e2e/run_e2e.py`, `tests/e2e/test_run_e2e.py` | M9.0 |
| **M9.2** | me | **`deploy/workload.sh`** (decision 4) + offline tests (fake kubectl/curl); `status` and `resume --dry-run` against the cluster (free). | `deploy/workload.sh`, `tests/avivops/test_workload_script.py` | M9.0 |
| **M9.3** | you, guided | **External setup** (decisions 7, 8): read this month's spend first; create the token (G8); add it as the `production` environment secret (A2); widen the WIF condition with `gcloud … providers update-oidc`. All free. I verify with `gh api` (secret name only) and `gcloud … describe`. | notes here; checklist G8, A2, C9 | M9.0 |
| **M9.4** | me | **`e2e.yml`** (decisions 3, 5, 6) + workflow policy tests: triggers (no `pull_request`), `permissions: {}` with `id-token` only in the three E2E jobs, all in `production`, the token only via `env:` in the `e2e` job, `restore` with `if: always()`, the concurrency group, actions pinned by SHA, and `ci.yml` still secret-free. | `.github/workflows/e2e.yml`, `tests/avivops/test_workflows.py` | M9.1, M9.2 |
| **M9.5** | you run, I verify | **Pre-merge live run** (decision 9b): resume, run the E2E from your laptop, pause. Paid ≈ $0.03. | results here | M9.1–M9.3 |
| **M9.6** | me | **Docs + PR:** phase README, roadmap M9 (as built) and the testing-strategy row, architecture §7 (E2E token, CI → GCP row), checklist G8/A2/C9, `deploy/k8s/README.md` (`workload.sh`, the E2E's effect on the state), limitations. Push, one PR. | docs | M9.5 |
| **M9.7** | you merge; then you + me | **After the merge:** the merge's deploy → automatic E2E run; one dispatched run cancelled mid-way to prove `restore`. Results in a docs-only PR (`avivops/m9-results`). | follow-up PR | your merge |

After each code subtask: `uv run pytest`, `uv run ruff check .`, one commit, a short report, then I wait for your "continue". External subtasks get one commit that records their non-secret results here.

## Acceptance criteria
- A run against production passes: one AvivOps comment for the first head SHA, the same comment updated for the second, no failure/fallback/degraded notice.
- The PR is closed and the branch deleted on success **and** on failure (offline tests for every failure path; one live cancelled run).
- Paused before → paused after (no Ingress, `replicas: 0`, `gcloud compute forwarding-rules list` empty); live before → live after.
- No paid call on `pull_request`; `ci.yml` unchanged and secret-free; the token readable only in `production` on `main`.
- Offline: 741 + new tests pass; `ruff check .` clean.

## Cost
Prices as recorded in M7/M8 (re-check if they look off on your bill). GCP costs count against the ₪70 budget; **Anthropic is billed separately** (not in the GCP budget).

| Item | Cost |
|---|---|
| One E2E run from paused: ~10–12 min of LB ($0.025/h) + pod ($0.016/h); the IP is free meanwhile | ≈ $0.007 (GCP) |
| Two simple-path reviews (open + push), ~$0.008 each in M4 | ≈ $0.02 (Anthropic) |
| GitHub Actions (public repository), the token, the WIF change | free |
| **Per run** | **≈ $0.03 ≈ ₪0.1** (exchange rate not checked) |
| M9 in total: laptop run + first automatic run + cancelled run (+ one retry margin) | ≈ $0.12, of which ≈ $0.03 GCP |

**Budget:** you've used ₪40 of ₪70. The reserved IP costs ≈ $0.24/day while paused, ≈ $4 (≈ ₪15) for the rest of December, which leaves ≈ ₪15 of room. M9 uses well under ₪1 of it. The certificate-renewal window from ~2026-12-29 (LB up for a while, ≈ $0.04/h) is the bigger item and still fits. Main risk: a `restore` that fails and leaves the LB up (≈ $0.6/day); a failed run emails you, and `deploy/workload.sh pause` fixes it.

## Risks
- **`restore` fails** (WIF or API hiccup) → LB keeps billing. Mitigation: separate `always()` job, red run + GitHub's failure email, one-command pause; M10 alerting.
- **Flaky timing:** HTTPS after resume took ~5½ min once; the wait is 15 min, the review wait 5 min (reviews took 7–11 s). A slow Autopilot cold start fails the run cleanly and still restores.
- **Token expiry (90 days)** → runs fail at preflight with 401; renew and update the secret. Noted in the checklist with the expiry date.
- **The token acts as you:** PRs and commits in the sandbox appear under your name. That's also what triggers the App, which allowlists your account.
- **Pending-run replacement** in the shared concurrency group (decision 6).

## Out of scope
The deferred live-path deploy (still for the certificate window); negative E2E paths that need a second account (allowlist denial) or a broken key (failure notice, already proven in M4.4); alerts, runbook, a narrower deploy identity (M10).

---

## Implementation notes

### M9.1: the E2E runner (2026-12-15)
`tests/e2e/run_e2e.py` as decisions 1–2; 38 offline tests in `tests/e2e/test_run_e2e.py` against a fake GitHub that plays the service's part (clean review, failure notice, degraded, fallback, a second comment, a replaced comment, nothing). Warning notices are recognised by the renderer's `> ⚠️ ` line, which model text can't produce (render.py escapes leading block characters). A failed run still reports its PR link (`E2EFailure.result`). Mutations caught: no cleanup, no author check, no warning check, a draft PR, a sweep that ignores age. `pytest` collects nothing from `run_e2e.py`. 779 passed.

### M9.2: `deploy/workload.sh` (2026-12-15)
`status | resume [--dry-run] | pause [--dry-run]` as decision 4. The HTTPS wait after a resume is 90 × 10 s = 15 min by default (the approval asked for at least ~10). `pause` attempts both the Ingress deletion and the scale, and fails if either failed; `kubectl delete` waits until the Ingress object is gone, i.e. until GKE's finalizer has removed the load balancer. 24 offline tests (fake `kubectl`/`curl`). Against the cluster (free): `status` → `paused`, image `…:1a06f28d3ca1`; `resume --dry-run` and `pause --dry-run` accepted by the server, nothing changed. 803 passed.
- **Found while writing it:** `github-deployer` has `container.developer` but no Compute permissions, so CI can't run `gcloud compute forwarding-rules list`. `restore` relies on the Ingress deletion completing instead; M9.5 compares that with your `gcloud` reading.

### M9.3: token, secret, WIF (you, 2026-12-15)
Spend before starting: **₪40 of ₪70** this month (Billing → Reports, read by you). Everything below is free; all values are non-secret.
- **Token (G8):** fine-grained, name `avivops-e2e`, resource owner `avivamidor1`, only `avivamidor1/avivops-sandbox`; Contents R/W, Pull requests R/W, Metadata R. **Expires 2027-03-15 06:14 UTC** (GitHub's `github-authentication-token-expiration` header). Checked with the token, read-only: the sandbox and its PRs readable (200); the only private repository it can see is the sandbox. Write access is exercised first in M9.5.
- **Secret (A2):** environment secret `E2E_GITHUB_TOKEN` in `production` (set 2026-12-15 06:19 UTC, from the file through stdin). The repository still has **no** repository-level Actions secrets. Local copy `~/.avivops/e2e_token`, mode 600, for the M9.5 laptop run.
- **WIF condition (C9),** read back: `assertion.repository_id == '1451926991' && assertion.ref == 'refs/heads/main' && assertion.environment == 'production' && (assertion.workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/deploy.yml@') || assertion.workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/e2e.yml@'))`. Provider `ACTIVE`; mapping, service account and bindings unchanged. `deploy.yml` still matches; it's next exercised by the M9 merge's deploy.

### M9.4: `e2e.yml` (2026-12-15)
- **Checked in GitHub's docs today** (the three open points of decisions 5–6): a `workflow_run` run gets `GITHUB_REF` = the default branch, so its OIDC `ref` is `refs/heads/main` and `workflow_ref` is `…/e2e.yml@refs/heads/main`: admitted by the M9.3 condition. `always()` runs even when the workflow is cancelled. Concurrency: by default one running and one pending run per group, a newer pending run replacing the older; GitHub now also offers `queue: max` (up to 100 pending). **Not adopted:** `deploy.yml` uses the default, and the docs don't say how mixed settings in one group behave. Consequence as planned: a manual E2E queued behind a running one replaces a *waiting* deploy, which then needs a re-run.
- **`.github/workflows/e2e.yml`**, as decisions 3, 5–8: `workflow_run` (`deploy`, `completed`, `main`) and `workflow_dispatch`; group `deploy-production`, never cancelled. Jobs `state` → `e2e` → `restore`, all in `production` with `contents: read` + `id-token: write`, each: checkout → WIF auth as `github-deployer` (no `token_format`: only GKE credentials are needed) → `get-gke-credentials`. `state` runs only after a successful deploy or on demand, and lets only `paused`/`live` through. `e2e` resumes only from `paused` (`workload.sh resume`, HTTPS wait 15 min), installs runtime dependencies only (`uv sync --frozen --no-dev`) and runs the runner with the token from the environment secret through `env:`. `restore` (`always()`, if `state` succeeded and was `paused`) pauses and reads the state back. Same action pins and uv version as `deploy.yml`/`ci.yml`; no `kubectl`/`gcloud` in the workflow itself, only the scripts.
- **`workload.sh status`** also writes `Workload: **<state>**, image \`<image>\`` to the job summary, so each run records the image it tested (the M9.1 limitation).
- **Tests:** `test_workflows.py` +9 (triggers, no `pull_request`; the shared concurrency group; settings equal to `deploy.yml`'s and the App's client ID equal to the manifest's; keyless auth in every job and no direct `kubectl`/`gcloud`; `state` read-only with the paused/live gate; resume only from paused, before the runner; the token in one step via `env:` and in no other workflow; `restore` with `always()` and a read-back; `ci.yml` never runs the E2E). The OIDC test now allows exactly `deploy` and the three E2E jobs. Mutations caught: `restore` without `always()`, a `pull_request` trigger, an unconditional resume, no read-back after the pause, a separate concurrency group. The runner started with runtime dependencies only (`uv run --isolated --no-dev`). **816 passed**, `ruff check .` clean.
- **Not verified yet:** the workflow on GitHub. It can authenticate only on `main`, so its first run is the M9 merge's (M9.7). GitHub validates the file's syntax when the branch is pushed (M9.6); `actionlint` isn't installed.

### M9.5: pre-merge live run from your laptop (2026-12-15, UTC)
You ran it on `avivops/m9-e2e` at `463f34f`; the image in the cluster was `…/avivops:1a06f28d3ca1` (the Dependabot uv bump's deploy).
- **`workload.sh status`** → `paused`. **`workload.sh resume`**: Ingress created, scaled to 1; pod Ready after **117 s** (cold start), HTTPS `/healthz` 200 and unsigned webhook 401 after **260 s** (4 min 22 s in all). Faster than M7's ~5½ min, well inside the 15-minute wait.
- **`run_e2e.py`** with the token file: preflight passed; opened [avivops-sandbox#6](https://github.com/avivamidor1/avivops-sandbox/pull/6) at `a0972dc90263` → review after **11.2 s**; pushed `b309b421e2f9` → the **same** comment ([#issuecomment-7726094476](https://github.com/avivamidor1/avivops-sandbox/pull/6#issuecomment-7726094476)) updated after **11.3 s**; PR closed, branch `avivops-e2e/20261215-063554-0edb4e0b` deleted; `passed`. The run ID was random (no `GITHUB_RUN_ID` outside Actions).
- **`workload.sh pause`** (chained with `;` so it runs whatever the E2E does): Ingress deleted, scaled to 0. `status` → `paused`.
- **Checked afterwards (read-only):**
  - PR #6: `closed`, not merged, non-draft, by `avivamidor1`, one changed file; open 25 s (06:35:57 → 06:36:22).
  - Exactly one comment, by `avivops-review-bot[bot]` with `performed_via_github_app.client_id` = `Iv23linHMZIiCHxJJEho`; marker `sha=b309b421e2f9…` (the second commit, not failed); no `> ⚠️` line; "Risk: 🟢 Low · Complexity 1/10 · Confidence 0.95". Created 06:36:08, updated 06:36:18.
  - No `avivops-e2e/*` branch left; the older branches (`m4-e2e`, `m5-container-e2e`, `test-pr`) untouched.
  - Cloud Logging (namespace `avivops`, 06:35–06:40): `missing_signature` ×2 (the resume check and the preflight's unsigned POST, both 401 by design); `opened` → queued → **`full`**, 8.7 s, risk low; `synchronize` → queued → **`full`**, 6.8 s, risk low; `closed` → `ignored: unsupported_action`. No other warnings or errors.
  - Load balancer gone: `gcloud compute forwarding-rules`, `target-https-proxies`, `url-maps` and `backend-services` all empty; `avivops-ip` back to `RESERVED`; `0/0`, no pods, no Ingress. So `kubectl delete` waiting for the Ingress object is a sufficient signal that the LB was removed, which is what `restore` relies on (M9.2).
- **Token write access** confirmed (branch, two commits, PR, close, branch deletion).
- **Cost:** ~5 min of LB + pod (≈ $0.004) and two simple-path reviews (≈ $0.016 at M4's per-review cost; Anthropic, outside the GCP budget). About $0.02 in all.

### M9.6: docs and limitations carried forward (2026-12-15)
Docs updated: the phase README (status, this file, the new resume/pause commands, the token's expiry), roadmap M9 (as built) and the testing-strategy rows, architecture D10 (as built, M9), §5 (`tests/e2e/`, `e2e.yml`, `workload.sh`) and §7 (the CI → GCP row now names `e2e.yml`; a new E2E → test-repository row), checklist G8 and A2 done (**expiry 2027-03-15** and how to renew), C9 (the widened condition), the secrets table, `deploy/k8s/README.md` (a new "E2E after every deploy" section with the state table, **the token-expiry reminder** and the manual command; pause/resume rows point to `workload.sh`). No new dependencies. 816 offline tests pass; `ruff check .` clean.

Carried into M9.7 and later:
- **Not yet run, only possible after the merge (M9.7):** `e2e.yml` itself: WIF from `e2e.yml` (both through `workflow_run` and `workflow_dispatch`), the environment secret reaching the runner, `restore` after a real run and after a cancelled one. The merge changes `deploy/`, so it starts a paused-path deploy and then the first automatic E2E (≈ $0.03). If authentication fails, the provider condition is the first suspect.
- **Every deploy now costs ≈ $0.03 more** and ~10 minutes of LB if paused, Dependabot merges included. Switching to dispatch-only is one line (drop the `workflow_run` trigger).
- **A failed `restore`** leaves the LB up (≈ $0.6/day) until someone pauses. GitHub emails on a failed run; M10's alerting can add a signal (e.g. a forwarding rule existing for more than an hour).
- **`restore` can't list forwarding rules** (`github-deployer` has no Compute permissions); it relies on the Ingress deletion completing, which M9.5 showed removes every LB resource.
- **Shared concurrency group, default queue:** a manual E2E queued behind a running E2E or deploy replaces a *waiting* deploy, which then needs a re-run. `queue: max` exists but isn't used.
- **The token expires 2027-03-15** (reminders in the README, the checklist and `deploy/k8s/README.md`). It acts as you in the sandbox: each run leaves a closed PR there as a record.
- **Coverage:** the E2E proves the happy path (open → review, push → update in place). Not covered live: coalescing, the failure notice (proven in M4.4), allowlist denial (needs a second account), reopen → `already_reviewed`.
- **The sweep reads up to 100 `avivops-e2e/*` branches**; more would need pagination (each run deletes its own, so this needs ~100 dead runs).
- **Still open from M8:** the live-path deploy test, with the certificate-renewal window (from about 2026-12-29; expiry 2027-01-28). An E2E run while live in that window would also exercise `deploy.sh`'s live path if a merge happens then.

### M9.7: after the merge, the first CI runs (2026-12-15, UTC)
PR [#23](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/23), merged as `59461e6`.
- **The merge's deploy** ([run 49485374038](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/49485374038)): **success**. CI ~30 s; `deploy` 1 min 14 s: WIF, push `…/avivops:59461e6c75ad`, `deploy.sh` `paused` → rollout Ready → `state after: paused`, back to 0.
- **The first automatic E2E** ([run 49485657317](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/49485657317), event `workflow_run`, started 2 s after the deploy finished): **failure, handled safely.**
  - `state` (07:10:52–07:11:02): WIF from `e2e.yml` through `workflow_run` worked (the M9.3 condition admits it); read `paused`, image `59461e6c75ad`.
  - `e2e` (07:11:06–07:16:22): WIF worked; `workload.sh resume`: Ingress created, scaled to 1, pod Ready after **15 s** (a warm node, the deploy had just run); `/healthz` 200 at ~07:16:20, then the unsigned POST answered **404**, not 401 → the step failed; the runner never started (no sandbox PR, no branch, **no paid reviews**).
  - `restore` (07:16:26–07:18:37): ran through `always()` after the failure, `pause` (Ingress deleted, scaled to 0), read back `paused`. **So `restore` is proven after a real failure.**
- **Diagnosis (read-only):** Cloud Logging shows **no pod log line** between 07:11 and 07:19: no `missing_signature` warning, which every unsigned POST that reaches the service logs (M9.5's resume check did, at 06:35:16). So the 404 came from the load balancer, not the app: right after a new Ingress starts answering, its routing hasn't reached every Google Front End, and a request can land on the default backend (404) a moment after another reached the pod. M7 saw resets and empty replies in the same phase; M9.5 happened to miss the window.
- **Checked afterwards:** `paused`; no forwarding rules or URL maps; `avivops-ip` `RESERVED`; no sandbox PR or `avivops-e2e/*` branch created. Cost ≈ 7½ min of LB + pod (≈ $0.005), no Anthropic calls.

### M9.7a: a stable-endpoint check in `workload.sh resume` (2026-12-15)
Approved by you after the diagnosis. Instead of one `/healthz` 200 followed by one unsigned-webhook check, `resume` now loops in **rounds**, 10 s apart: each round checks `/healthz` (and, only if it's 200, an unsigned webhook); a round passes with 200 **and** 401; any other result starts the count over and is logged; **3 rounds in a row** (`AVIVOPS_STABLE_ROUNDS`) end the wait; at most 90 rounds (~15 min, as approved). That's ~20 s more on a resume once HTTPS is up.
- **Tests:** the fake `curl` answers from per-endpoint sequences. New: the M9.7 pattern (`/healthz` 200 then webhook 404) doesn't pass and is logged, then passes after three good rounds; a 502 mid-streak starts over; an endpoint that never settles fails; the number of rounds is settable; the default 90 × 10 s and 3 rounds. Mutations caught: one round (the old behaviour), no reset on failure, a round that ignores the webhook. 28 tests in `test_workload_script.py`.
- **Not changed:** `deploy.sh`'s live path has the same single-check pattern, but it runs against a load balancer that already exists (routing settled), so it's left as is (noted for M10). The runner's preflight is also single-shot; it runs only after `resume` has seen 3 stable rounds, or against an already-live workload.
- **Next (after this PR's merge):** it changes `deploy/`, so the merge deploys and starts the next automatic E2E (≈ $0.03), which re-tests the fixed path; then, with your OK, one dispatched run cancelled during the E2E step to prove `restore` on a cancel (≈ $0.03).

### M9.7 (continued): the M9.7a merge's deploy failed (2026-12-15, UTC)
PR [#24](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/24), merged as `1f9b95f`.
- **Deploy** ([run 49488679347](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/49488679347)): CI green, then the deploy job failed at **"Smoke test the image to be pushed"**, before the push: `FAIL: no 'worker queue stopped' log line after SIGTERM`, although the container log printed right below it contains `worker queue stopped`, `dropped: 0`. Nothing was pushed or deployed: the cluster still runs `…:59461e6c75ad`, `paused`, no forwarding rules.
- **E2E** ([run 49488830763](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/49488830763), `workflow_run`): all three jobs **skipped**, as designed after a failed deploy. No resume, no cost.
- **Cause: a race in the M8 smoke test, not in the service.** `deploy/smoke-test.sh` ran `docker logs … | grep -q '"worker queue stopped"'` under `set -o pipefail`. `grep -q` exits at the first match; `docker logs`, still writing the three lines after it, dies of SIGPIPE; `pipefail` turns that into a failed pipeline, so the check failed although the line was there. **Reproduced locally** (free): against one stopped container, that pipeline failed **12 of 500** tries; reading the logs into a variable first failed **0 of 500**. It had passed about ten times since M8 (CI and deploys) by luck.

### M9.7b: the smoke-test race, and three more fixes found by reviewing the chain (2026-12-15)
You asked for the fix and for anything else that could fail the next run. Reviewing deploy → `e2e.yml` → `workload.sh` → the runner found three more:
1. **The smoke-test race** (the cause above): the logs are read once into a variable, then searched (as the secrets check already did). A policy test now rejects, in every `deploy/*.sh` (all `set -euo pipefail`), a pipe into an early-exit reader (`grep -q`, `grep -m`, `head`) unless the line ends in `|| true` (`docker port … | head -n 1 … || true` is the one such line). The fixed script passed **10 of 10** real runs locally and left no containers.
2. **The token was first used after the paid resume.** The `production` environment secret had never been read by a `workflow_run` job (the last unproven link), and a missing secret or an expired token (2027-03-15) would have cost a resume before failing. New: `run_e2e.py --check-token` (one free GitHub read, no service call, nothing created), run in the `e2e` job **before** the resume. Checked for real with your token file: `avivamidor1/avivops-sandbox readable`.
3. **The install ran after the resume.** `setup-uv` and `uv sync --frozen --no-dev` now come first, so a broken install costs nothing either.
4. **The resume wait wasn't capped at 15 minutes.** 90 rounds of 10 s, but a round also waits for up to two 10-s curl timeouts: up to ~45 min, beyond the `e2e` job's 30-minute limit (`restore` would still have run, but the job would have been killed instead of failing with a message). New: a wall-clock limit, `AVIVOPS_HTTPS_TIMEOUT_S` (900 s), whichever comes first; the `e2e` job's limit is now **45 min** (rollout 5 + wait 15 + two reviews 2 × 5 + setup).
- **Tests:** +3 runner tests (`--check-token` reads only the repository and calls no service; a rejected token fails with the renewal hint and no token in the output; unknown arguments rejected before any call), +1 `workload.sh` test (the wall-clock limit), +5 workflow tests (no early-exit pipes, ×3 scripts; the pattern catches the M9.7 line; the free steps before the resume; room in the job's time limit). Mutations caught: the race put back, no wall-clock limit, no token check, a token check that checks nothing, the old 30-minute limit. **830 passed** with an empty environment, `ruff check .` clean.
- **Reviewed and left as they are:** the runner's preflight (single-shot, but it now runs only after 3 stable rounds); a webhook lost by a 502 during delivery (GitHub doesn't retry it; after the stable check unlikely, and the runner would fail after 5 min with "no AvivOps comment yet", then `restore` pauses); `deploy.sh`'s live path (single check, settled LB; M10); `restore`'s `kubectl delete --timeout=5m` (took 2 min) within its 15-minute job.
- **Next (after this PR's merge):** it changes `deploy/` and `e2e.yml`, so the merge deploys (smoke test fixed) and starts the automatic E2E, the first full CI run: token check → resume with the stable check → E2E → restore. ≈ $0.03. Then the cancelled-run test of `restore` with your OK.

### M9.7 (end): the first full CI run passes (2026-12-15, UTC)
PR [#25](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/25), merged as `5aa1878`.
- **Deploy** ([run 49491491200](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/49491491200)): **success**, the fixed smoke test included; `paused` → push `…/avivops:5aa1878e9eb2` → rollout Ready → `state after: paused`.
- **Automatic E2E** ([run 49491764865](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/49491764865), `workflow_run`): **success**, all three jobs.
  - `state` (07:51:29–07:51:45): `paused`, image `5aa1878e9eb2`.
  - `e2e` (07:51:49–07:58:50): install, then **token check** `avivops-sandbox readable`. That proves the `production` environment secret reaches a `workflow_run` job. WIF; `resume`: pod Ready after **14 s** (warm node), HTTPS stable for 3 rounds after **378 s** (no unstable round logged this time). Runner: preflight passed; [avivops-sandbox#7](https://github.com/avivamidor1/avivops-sandbox/pull/7) opened at `70e5989c5b62` → review after **10.9 s**; pushed `beb3c4ace788` → **same** comment ([#issuecomment-7727881050](https://github.com/avivamidor1/avivops-sandbox/pull/7#issuecomment-7727881050)) updated after **11.0 s**; PR closed, branch `avivops-e2e/20261215-075819-49491764865` deleted; `passed`.
  - `restore` (07:58:54–08:00:46): `pause` (Ingress deleted, scaled to 0, ~1¾ min), read back `paused`.
- **Checked afterwards (read-only):**
  - PR #7: `closed`, not merged, non-draft.
  - Exactly one comment, by `avivops-review-bot[bot]` (client ID `Iv23linHMZIiCHxJJEho`); marker `sha=beb3c4ace788…` (the second commit, not failed); no `> ⚠️` line; "Risk: 🟢 Low · Complexity 1/10 · Confidence 0.95".
  - No `avivops-e2e/*` branch left.
  - Cloud Logging (07:52–08:01): `missing_signature` ×4 (the three resume rounds and the runner's preflight; 401 by design); `opened` → **`full`** in 7.3 s; `synchronize` → **`full`** in 6.9 s; `closed` → `ignored: unsupported_action`. No errors.
  - Forwarding rules, target HTTPS proxies, URL maps, backend services: **0**; `avivops-ip` `RESERVED`; `paused`.
- **So the acceptance criteria hold:**
  - E2E passes against production;
  - cleanup ran (PR closed, branch deleted; on the failure path in the first run nothing had been created);
  - paused before → paused after;
  - no paid call on `pull_request`;
  - the token is read only in `production` on `main`;
  - ≈ cents per run.
- **Skipped (your choice, 2026-12-15):** the dispatched run cancelled mid-way. `restore` is proven after a real failure (run 49485657317), and GitHub's docs say `always()` also runs on a cancel; not observed live.
- **Cost of all M9 live runs:**
  - M9.5 laptop: ≈ $0.02.
  - First CI E2E (failed at resume): ≈ $0.005, no reviews.
  - Skipped E2E: $0.
  - This run: ~9 min of LB + pod ≈ $0.006 plus two reviews ≈ $0.015.
  - **≈ $0.05 in all**, of which ≈ $0.015 GCP; the rest is Anthropic, outside the GCP budget.

### Carried forward from M9 (into M10 and later)
- **Every deploy now runs a paid E2E** (≈ $0.03; ~9 min of LB from paused), Dependabot merges included. Dispatch-only is one line (drop `workflow_run`).
- **A failed `restore` leaves the LB up** (≈ $0.6/day); GitHub emails on a failed run. M10 alerting could watch for a forwarding rule older than an hour.
- **`restore` on a cancelled run** is documented by GitHub but not observed live.
- **The E2E token expires 2027-03-15**: renew it before then (checklist G8). It acts as you in the sandbox; each run leaves a closed PR there.
- **`deploy.sh`'s live path** still uses a single HTTPS + webhook check; fine on a settled LB, but the same 3-round check could be reused (M10).
- **Live coverage is the happy path** (open → review, push → update in place); coalescing, the failure notice (M4.4), allowlist denial and `already_reviewed` aren't exercised by the E2E.
- **Shared concurrency group with the default queue:** a manual E2E queued behind a running run replaces a waiting deploy.
- **Still open from M8:** the live-path deploy test and the certificate renewal, from about 2026-12-29 (expiry 2027-01-28).

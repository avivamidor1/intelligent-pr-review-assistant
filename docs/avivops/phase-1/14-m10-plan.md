# 14 — M10 plan (Step B): operational readiness & Phase 2 backlog

> Written 2026-12-15 · **Status: done 2026-12-15 (M10.0–M10.7); Phase 1 complete.** Approved 2026-12-15, decisions 1–9 as written; later changes by you: the Anthropic spend limit skipped for now (M10.3), and **decision 8, the Phase 2 backlog, dropped** (M10.7): Phase 1 closes without it, and architecture §9 remains the list of future extensions. Cleanup: the local ignored files (`workflow.png`, root `__pycache__/`, `.DS_Store` ×3) deleted; every tracked file kept; the 13 old milestone branches deleted locally and on GitHub once each PR was verified merged (M10.1).
> Branch: `avivops/m10-ops` (from `main` at `37d0b1f`).

## Goal
You can tell when AvivOps is broken, or when it was left running, and you know what to do about it: alerts by email, a budget and an Anthropic spend limit, a runbook with a rehearsed rollback, a main README that shows the system as it is now, a Phase 2 backlog, and a repository without leftovers.

Deliverables: alert policies kept as files in the repository with offline tests, created by you in GCP with guidance; a checked GCP budget and an Anthropic spend limit; `runbook.md`; a rewritten main `README.md` with a Mermaid diagram; `phase-2-backlog.md`; a repository cleanup you approve file by file; updated phase docs; one PR.

## Starting point (checked 2026-12-15, read-only, free)
- `main` = `origin/main` = `37d0b1f`; working tree clean; **830 tests pass**, `ruff check .` clean (re-run on this branch).
- Workload **paused**: `replicas=0`, no Ingress, image `…/avivops:5aa1878e9eb2`. No forwarding rules. `avivops-ip` (`34.117.122.90`) is `RESERVED`.
- Certificate `ACTIVE`, **expires 2027-01-28 16:07 UTC**. It renews only while the LB is up, from about 2026-12-29.
- Images in Artifact Registry, newest first: `5aa1878e9eb2` (deployed), `59461e6c75ad`, `1a06f28d3ca1`, `6c7380859dd3`, `ef5a8ee13eb3`.
- Monitoring: the `logging` and `monitoring` APIs are enabled. There are **no log-based metrics**; I couldn't list alert policies or notification channels, because those commands need gcloud's `alpha`/`beta` components, which aren't installed. I declined the install prompt.
- Budget: the ₪70 budget exists (C2, M6). The CLI can't read it: the Billing Budget API is disabled, and I didn't enable it. **The last recorded spend is ₪40 of ₪70 (2026-12-15, M9.3).** Please read this month's current figure in *Billing → Reports* before the first paid step (M10.2).
- Log shape that the alerts can use: every job ends in one `review job finished` line with an `outcome` field. `fatal`, `github_error` and `timeout` are logged at **ERROR**; `degraded`, `fallback` and `adapter_error` at WARNING. "review engine failed" and the queue's errors are also ERROR. No log line contains PR content (D11).

## Decisions (for your approval)

1. **Alerts: three policies, one email channel** (roadmap M10.1, checklist C10). Each one is recommended for the low, mostly-paused traffic of Phase 1:
   - **A1 `avivops-error-logged`**, a *log-match* alert: any entry with `severity>=ERROR` from the `avivops` container in namespace `avivops`. This covers failed jobs (`fatal`, `github_error`, `timeout`), engine failures, failed comment posts and queue errors. At a few reviews a day, **one failure is worth an email** (the roadmap's "N in 15 min" with N = 1). Notifications are limited to one per 30 minutes, and the incident closes automatically after 1 day. It doesn't need a log-based metric.
   - **A2 `avivops-container-restarts`**, a metric alert: `kubernetes.io/container/restart_count` increases in 15 min (CrashLoopBackOff from a bad config, OOM). Deploys replace the pod, which is not a restart, so they don't trigger it.
   - **A3 `avivops-left-running`** (new; carried forward from M9): `kubernetes.io/container/uptime` of the `avivops` container is **> 3 h**. Every resume starts the pod and every pause stops it, so this means "the LB has been up for 3 hours". That's the signal for a failed `restore` or a forgotten pause (≈ $0.6/day). In the planned live windows (certificate renewal, demos), it's a reminder you can ignore.
   - **Dropped:** the roadmap's "no successful job in 24 h while deliveries arrive". While paused, nothing arrives, so it would be silent or noisy and never useful. A1 plus the E2E after every deploy cover the loop. Noted in the backlog.
   - *Alternative:* a counting log-based metric with a threshold (N > 1 in 15 min). It's a user-defined metric, so it's billable, with more parts for no benefit at this volume.

2. **Policies as files, created by hand** (like `artifact-registry-cleanup.json`): `deploy/monitoring/alert-*.json` in Cloud Monitoring's `AlertPolicy` format, without a channel ID (you add it when you create the policy). New offline tests check that each filter is scoped to namespace `avivops` and container `avivops`, that A1 is a log-match on `severity>=ERROR` with a rate limit, the thresholds, and that no file contains an email address or a project-specific channel ID. You create the email channel in the console. You create the policies with `gcloud alpha monitoring policies create --policy-from-file` (needs `gcloud components install alpha`: local and free) or by pasting the JSON in the console. *Alternative:* console clicks only, documented in the runbook. Nothing reviewable or tested.
   - Side effect: the files sit under `deploy/`, so **the M10 merge triggers a deploy plus the automatic E2E (≈ $0.03)**. That's also a free re-check of the chain. *Alternative:* put them in `ops/monitoring/` (no deploy on merge). I recommend `deploy/`, where everything else applied by hand already lives.

3. **The fire drill is free** (roadmap acceptance: "a forced failure triggers an alert"). Write **one synthetic ERROR entry** through the Logging API, as the `k8s_container` resource of `avivops/avivops` with a payload marked `"drill": true`, then confirm that the A1 email arrives and close the incident. That tests the filter, the policy and email delivery, and it doesn't need a resume or a broken key. A3 and A2 are checked by viewing their charts against past data (the uptime series from the M9 runs). *Alternative, not recommended:* a real failure in production (wrong Anthropic key in Secret Manager + resume + a sandbox PR). There's only one environment, so it's risky, and it costs ≈ $0.01 of LB.

4. **Budget and Anthropic (M10.2), done by you, guided:**
   - GCP budget: confirm that ₪70 has thresholds at 50/90/100% of **actual** spend plus **100% forecasted**, and that the email recipients are right. Add the forecasted rule if it's missing (free).
   - Anthropic Console: a **monthly spend limit** on the workspace or key `avivops-prod`, e.g. $10, with an email notification at 50%. Today's use is cents a day. I'll check the console's current options with you, since I can't see them.

5. **Runbook (M10.3): `docs/avivops/phase-1/runbook.md`**, one page of symptom → check → fix, with the exact commands:
   - status, resume, pause, and the "left running" alert;
   - deploy, and **rollback** with `deploy.sh <earlier tag>` (or `rollout undo` while live);
   - rotating each secret (Anthropic key, App private key, webhook secret);
   - **certificate renewal** (window from 2026-12-29, expiry 2027-01-28);
   - **E2E token renewal** (before 2027-03-15);
   - redelivering webhooks;
   - reading logs (saved Cloud Logging queries for a PR, a delivery, a job);
   - the common failures from §8 and from M9 (a red `restore`, a 404 right after a resume, a smoke-test failure, 401 at the token check);
   - what each alert means.
   It links to `deploy/k8s/README.md` rather than repeating it.

6. **Rollback rehearsal on the paused path** (roadmap acceptance: "rollback rehearsed once"). From your laptop: `deploy/deploy.sh …:59461e6c75ad` (the previous image). The workload is paused, so it starts one pod, verifies it and scales back to 0. Then `deploy/deploy.sh …:5aa1878e9eb2` to roll forward. That's two pod cold starts, **< $0.002**, no LB, no Anthropic. Each step is your explicit OK. *Not now:* a live rollback (`rollout undo`), which needs the LB up. It fits the certificate-renewal window, together with the live-path deploy deferred since M8.

7. **Main `README.md` rewritten** (your subtask 1). Top: what AvivOps is, then a **Mermaid diagram**: GitHub App webhook → HTTPS Ingress (static IP, managed cert) on GKE Autopilot → FastAPI (signature, filter, allowlist, `202`) → in-process worker queue → GitHub client → adapter → LangGraph engine → renderer → one PR comment, updated in place. Alongside it: Secret Manager, Cloud Logging and Anthropic, and the CI/CD chain `ci.yml` (PRs) → `deploy.yml` (merge to `main`) → `e2e.yml`. Then short sections:
   - how a review flows;
   - deploy and CI/CD;
   - E2E;
   - **pause/resume** with `deploy/workload.sh`;
   - **costs** (paused ≈ $0.24/day for the IP; live ≈ $0.04/h; an E2E ≈ $0.03; a review ≈ $0.01–0.2 on Anthropic);
   - data processors (GitHub, Google Cloud, Anthropic);
   - limitations;
   - links to `docs/avivops/phase-1/` and the runbook.
   **Kept:** the CLI usage that still works (I re-check each command), the engine's graph diagram, and its design, limitations and AI-tools sections, shortened where they repeat `docs/PLAN.md`. Changing the README doesn't trigger a deploy (it isn't in `deploy.yml`'s paths).

8. *(Dropped in M10.7, your decision: Phase 1 closes without a backlog file.)* **Phase 2 backlog (M10.4): `docs/avivops/phase-2-backlog.md`**, ordered, each item with why, its rough cost and its trigger. Items:
   - a durable queue (Pub/Sub or Cloud Tasks) and a separate worker;
   - a database (installations, jobs, history);
   - multiple replicas and zero-downtime deploys;
   - a public App with tenant records and quotas;
   - Check Runs and inline comments;
   - Terraform;
   - a staging environment;
   - a narrower deploy identity with namespace RBAC (from M9 decision 8);
   - the 3-round check in `deploy.sh`'s live path;
   - `queue: max` for the concurrency group;
   - E2E coverage of coalescing, failure notices and allowlist denial;
   - the dropped "no success in 24 h" alert;
   - metrics and tracing;
   - the cancelled-run `restore` test.

9. **Repository cleanup** (your subtask 2): the table below. **I delete or move nothing until you approve each row.** Every doc and test that names a removed or moved file is updated in the same commit, and the tests stay green.

### Cleanup candidates

"Tracked" = in git. "Ignored" = local only, matched by `.gitignore`. The plan files 05–13 are a historical record, so mentions of a file there aren't counted as references to update.

| File | Status | Referenced by | Recommendation |
|---|---|---|---|
| `workflow.png` | **ignored**, local (36 KB, 2026-11-19) | Written by `src/agent_workflow/graph.py` (`__main__`); `.gitignore` rule; README "Graph diagram" line; PLAN.md §13; `docs/phases.md` (history) | **Delete the local file.** Keep the generator and the ignore rule: removing them would touch `src/` and trigger a deploy for nothing. The README already shows the same graph in Mermaid; the "Graph diagram" line stays as a dev note, and the file is regenerated on demand. |
| `__pycache__/analyze_pr.cpython-312.pyc` (root) | **ignored**, local | none | **Delete** (stale bytecode). |
| `.DS_Store`, `docs/.DS_Store`, `docs/avivops/.DS_Store` | **ignored**, local | none | **Delete** (macOS litter; harmless either way). |
| `code_review_output.json` | **tracked** | **`tests/avivops/test_render.py`** (the renderer's snapshot input, with `fixtures/rendered_sample_review.md`); README (the assignment's deliverable link + CLI example); `cli.py` (default `--output` *name*, not this file); `analyze_pr.py` docstring; PLAN.md §0/§13; `langfuse/.env.example`; `01-assessment.md`; `docs/phases.md` | **Keep at the root.** It's the assignment's deliverable (the sample review) and a test fixture. *Alternative:* move it with `pr_input.json` to `examples/` (update the test path, README, PLAN.md, the docstrings and `langfuse/.env.example`; `cli.py` changes would trigger a deploy). Tidier root, but it breaks the assignment's documented `analyze_pr.py --pr pr_input.json --output code_review_output.json`. |
| `pr_input.json` | **tracked** | **`tests/test_pipeline.py`** (`SAMPLE_RAW`, many tests); README, PLAN.md (§0, §13, the setup step), `cli.py` and `analyze_pr.py` docstrings, `langfuse/.env.example`, `01-assessment.md`, `03-roadmap.md` (M1), `docs/phases.md` | **Keep.** It's the assignment's input and the engine tests' main fixture. Moving it goes with the row above. |
| `analyze_pr.py` | **tracked** (3-line shim) | README and PLAN.md (the assignment's command), `.env.example` comment, `cli.py` (`prog=`, docstrings), `langfuse/.env.example`, `01-assessment.md`, `docs/phases.md`. Not in the Dockerfile or `.dockerignore` (the image runs `python -m avivops`) | **Keep.** It's the entry point the assignment names; the CLI still works. `uv run analyze-pr` is the script alternative. Deleting it breaks the documented command for no gain. |
| `requirements.txt` | **tracked**; **identical to a fresh `uv export`** today (checked) | README (pip install, the regenerate command, the Langfuse note); PLAN.md §1/§13; `01-assessment.md`; `03-roadmap.md` (M0.3); `docs/phases.md`. **Not** used by the Dockerfile, CI or Dependabot (all uv). (`preprocessing.py` and `context.py` mention the *name* as a file pattern, unrelated.) | **Keep**, for the README's plain-pip path. Its risk is silent drift: nothing checks it. *Optional:* a small offline test that compares it with `uv export --frozen` (uv is already in CI). *Alternative:* delete it and make the README uv-only (AGENTS.md says uv). Your call: I'd keep it and add the check. |
| `docs/phases.md` | **tracked** (2,400+ lines) | README (AI-tools section); PLAN.md §14 link; `src/agent_workflow/config.py` comments (two "Chosen in Phase 4" notes); `01-assessment.md`, `03-roadmap.md`, phase README | **Keep.** It's the engine's decision log, the record the README cites for how the work was done. Moving it would change `src/` comments (deploy) and a dozen links. |
| `langfuse/` (`docker-compose.yml`, `.env.example`; local `langfuse/.env` ignored) | **tracked** | README, PLAN.md, `.env.example`, `.dockerignore` (excluded), ruff `src` note | **Keep** (optional dev tooling, documented; never in the image). |
| `.pytest_cache/`, `.ruff_cache/`, `.venv/`, `*/__pycache__/` | **ignored**, local | — | **Leave** (tool caches, recreated on every run). |
| Old milestone branches: 13 local and 13 on `origin` (`avivops/m2-…` to `avivops/m9-smoke-race`, `avivops/phase-1`) + `origin/dependabot/docker/astral-sh/uv-0.13.15` (#21) | git refs, not files | PR history only | **Optional.** The PRs were squash-merged, so git sees none of them as merged and `git branch -d` would refuse. Deleting them needs `-D`, after I confirm with `gh` that each one's PR is merged. Remote deletion is your action on GitHub (or, with your OK, `git push origin --delete …`). PRs keep their history either way. |

Also small doc consistency fixes, no files removed:
- `02-architecture.md`'s header still says "proposal, not yet approved, not yet implemented".
- `pyproject.toml`'s `description` still says only "A LangGraph CLI…". *Optional:* changing it triggers a deploy, which happens anyway if decision 2 puts files under `deploy/`.

## Subtasks (in order)

| # | Who | Subtask | Files / output | Depends on |
|---|---|---|---|---|
| **M10.0** | me | Commit this plan. | `14-m10-plan.md` | your approval |
| **M10.1** | me | **Cleanup** (decision 9): only the rows you approve; docs and tests updated; tests green. Local deletions of ignored files are listed in the report (no commit content). | the approved rows | M10.0 |
| **M10.2** | me | **Alert policy files** + offline tests (decisions 1–2). | `deploy/monitoring/alert-*.json`, `tests/avivops/test_monitoring_policies.py` | M10.0 |
| **M10.3** | you, guided | **External setup, free:** read this month's spend; email notification channel; the three policies; budget thresholds incl. forecast; Anthropic spend limit and alert. I verify read-only. | notes here; checklist C10, C2, the Anthropic row | M10.2 |
| **M10.4** | you run, I verify | **Drills:** the synthetic-entry fire drill for A1 (free); rollback rehearsal on the paused path (`deploy.sh` previous tag, then back; < $0.002, each with your OK). | results here | M10.3 |
| **M10.5** | me | **Runbook** (decision 5), including what M10.4 showed. | `runbook.md` | M10.4 |
| **M10.6** | me | **Main README** (decision 7): diagram, current architecture, CI/CD, E2E, pause/resume, costs, the CLI usage re-checked (free commands only: `--help`, a missing file → exit 2). | `README.md` | M10.1, M10.5 |
| **M10.7** | me | **Phase 2 backlog + docs + PR:** `phase-2-backlog.md`; phase README (status, M10, links), roadmap M10 as built, architecture §5 (`deploy/monitoring/`) and its header, checklist C10/C2/Anthropic, `deploy/k8s/README.md` pointers; limitations. Push, one PR. | docs | M10.6 |
| **M10.8** | you merge; then me | **After the merge:** the merge's deploy and automatic E2E (≈ $0.03, if decision 2 keeps `deploy/`); results in a docs-only follow-up PR if anything is worth recording. | follow-up PR | your merge |

After each code subtask: `uv run pytest`, `uv run ruff check .`, one commit, a short report, then I wait for your "continue". External subtasks get one commit recording their non-secret results here.

## Acceptance criteria
- An ERROR entry from the `avivops` container produces an email (fire drill); the three policies exist and point to the email channel.
- The budget has actual and forecasted thresholds; the Anthropic key has a spend limit and an alert.
- Rollback rehearsed once: `deploy.sh` with the previous tag, then forward again; back to `paused` on `5aa1878e9eb2`, no LB.
- `runbook.md` covers deploy, rollback, rotation, redelivery, logs, certificate and token renewal, and each alert.
- The README shows the current architecture with a Mermaid diagram and links to `docs/avivops/phase-1/`; its CLI commands work as written.
- The cleanup rows you approved are done; no doc or test names a removed file; 830+ tests pass; `ruff check .` clean.

## Cost
| Item | Cost |
|---|---|
| Alert policies, email channel, log-match alerts | **free**: Google says alerting won't be charged before 2027-09-01, and log-match alerts return no points. GKE system metrics (restart count, uptime) are free. No user-defined log-based metric is added. |
| Fire drill (one log entry) | free (inside Logging's free ingestion) |
| Rollback rehearsal (2 × paused-path `deploy.sh`) | < $0.002 (pod cold starts, no LB) |
| M10 merge: deploy + automatic E2E (if decision 2 keeps `deploy/`) | ≈ $0.03 (≈ $0.007 GCP + ≈ $0.02 Anthropic) |
| Reserved IP while paused (runs anyway) | ≈ $0.24/day, ≈ $4 (≈ ₪15) for the rest of December |
| **M10 in total** | **≈ $0.03**, of which < $0.01 GCP |

**Budget:** ₪40 of ₪70 recorded on 2026-12-15; the IP adds ≈ ₪15 by month end, which leaves ≈ ₪15 of room before the alerts. M10 uses well under ₪1. The certificate-renewal window (from 2026-12-29, LB ≈ $0.04/h) is the next real item and still fits. Anthropic is billed separately.

## Risks
- **Email noise from A3** during intended live windows: one email per window. Acceptable, or snooze the policy in the console.
- **A1 fires on any ERROR**, including a GitHub outage burst. The rate limit caps it at one email per 30 min.
- **Alerting pricing changes** (2027-09-01 at the earliest): the backlog notes it to re-check then (≈ $0.35 per metric reference a month; log-match policies are expected to stay outside that).
- **The rollback rehearsal changes the deployed image** for a few minutes; a merge during that window would race it. Rule: no merges while it runs.

## Out of scope
The live-path deploy and the live rollback (certificate-renewal window); any new code in `src/`; metrics or tracing stacks; uptime checks (they'd alert all the time while paused); anything in the Phase 2 backlog.

---

## Implementation notes

### M10.1: repository cleanup (2026-12-15)
Approved by you: the local ignored files only, and the old branches; every tracked file is kept (`code_review_output.json`, `pr_input.json`, `analyze_pr.py`, `requirements.txt`, `docs/phases.md`, `langfuse/`), so no doc or test needed a change.
- **Deleted (local, ignored, not in git):** `workflow.png` (regenerate with `uv run python -m agent_workflow.graph`; the generator and the ignore rule stay), the root `__pycache__/` (stale `analyze_pr` bytecode), `.DS_Store`, `docs/.DS_Store`, `docs/avivops/.DS_Store`. Each was confirmed ignored and untracked first.
- **Branches deleted, locally and on GitHub:** before deleting, `gh` showed for each one exactly one PR, `MERGED`, whose head commit equals both the local and the remote tip (squash merges, so `git branch -d` would have refused):

  | Branch | PR | Tip |
  |---|---|---|
  | `avivops/phase-1` | #12 | `a6ae3f553786` |
  | `avivops/m2-webhook-service` | #13 | `63e69de8d711` |
  | `avivops/m3-github-client` | #14 | `61d914ed7873` |
  | `avivops/m4-review-pipeline` | #15 | `8bb1b7becf56` |
  | `avivops/m5-container` | #16 | `ad7b7685846b` |
  | `avivops/m6-gke-deploy` | #17 | `12292b37e201` |
  | `avivops/m7-ingress-https` | #18 | `90b7954c8001` |
  | `avivops/m8-cicd` | #20 | `590a87ce4b23` |
  | `avivops/m8-results` | #22 | `3c92c4d060fe` |
  | `avivops/m9-e2e` | #23 | `538e55b0c781` |
  | `avivops/m9-resume-check` | #24 | `30d79c393bdc` |
  | `avivops/m9-smoke-race` | #25 | `4b22157229cc` |
  | `avivops/m9-results` | #26 | `63855b7d7f0b` |

  The PRs keep their commits and history on GitHub. **Left as is:** `origin/dependabot/docker/astral-sh/uv-0.13.15` (not in the approved 13).
- **Doc consistency:** `02-architecture.md`'s header no longer says "not yet approved, not yet implemented". `pyproject.toml`'s description is unchanged (optional; it would trigger a deploy).
- Not added: the optional `requirements.txt` drift test (not approved).

### M10.2: alert policy files (2026-12-15)
`deploy/monitoring/alert-error-logged.json`, `alert-container-restarts.json`, `alert-left-running.json`, in the Monitoring API's `AlertPolicy` format (field names checked against Google's log-based alerting docs and the `alertPolicies` reference today):
- **`avivops-error-logged`** (severity ERROR): `conditionMatchedLog` on `severity>=ERROR` from `k8s_container` cluster/namespace/container `avivops`; `notificationRateLimit` 1800 s; `autoClose` 1 day; no `labelExtractors`, so nothing from the entry is copied into the incident.
- **`avivops-container-restarts`** (ERROR): `kubernetes.io/container/restart_count`, `ALIGN_DELTA` over 900 s, summed across pods, > 0.
- **`avivops-left-running`** (WARNING): `kubernetes.io/container/uptime`, `ALIGN_MAX` over 300 s, > 10 800 s (3 h).
- Both metric policies use `EVALUATION_MISSING_DATA_INACTIVE`: a paused workload has no pod and no data, so an open incident closes instead of repeating the last value. `autoClose` 1800 s (the API's minimum).
- Each `documentation` says what fired, what to check and points to `runbook.md` (written in M10.5). **No `notificationChannels`**: the channel is attached when you create the policy (M10.3), so no address or channel ID is committed.
- **Tests:** `test_monitoring_policies.py`, 13 offline checks: exactly these three files, enabled and documented, no channel/project/address/secret, every filter scoped to the container (and no `OR`), the log-match's severity and rate limit, the metric types, aligners, thresholds and missing-data rule, no user-defined (billable) log-based metric. Mutations caught: the namespace clause dropped, a channel added, the missing-data rule removed. **843 passed**, `ruff check .` clean.
- **Not verified yet:** that the API accepts the files. That happens when you create them (M10.3); `gcloud alpha monitoring policies create --policy-from-file` validates on the server.

### M10.3 (in progress): the first policy creation was rejected (2026-12-15)
- **Channel:** `AvivOps email` created by you (`…/notificationChannels/17344398727356126793`, type `email`, enabled). The address isn't recorded here.
- **Rejected:** `gcloud monitoring policies create` refused `alert-container-restarts.json` (first in the loop, which then stopped): `INVALID_ARGUMENT … evaluation_missing_data … must have a non-zero duration`. Checked afterwards: **no alert policies exist** in the project.
- **Cause:** the API accepts `duration` only in whole minutes, and `evaluationMissingData` needs at least 60 s. M10.2 had `"0s"`, and the offline tests didn't know the rule.
- **Fix:** `"duration": "60s"` in both metric policies (an alert at most a minute later; neither is time-critical). The test now requires a whole-minute duration of at least 60 s; `"0s"` and `"90s"` are both caught. 843 passed, `ruff check .` clean. Re-run of Step 4 pending.

### M10.3: external setup (you, 2026-12-15)
- **Policies created** by you from the fixed files (`5bed6b5`) with `gcloud monitoring policies create --policy-from-file … --notification-channels …` (GA command; only the channel needed gcloud's `beta` component). No errors.
- **Checked read-only** (`gcloud monitoring policies list`, `gcloud beta monitoring channels describe` without labels, so the address isn't printed):

  | Policy | ID | Severity | Channel | Matches its file |
  |---|---|---|---|---|
  | `avivops-error-logged` | `3685052804821006049` | ERROR | `17344398727356126793` | filter; rate limit 1800 s; auto-close 86 400 s |
  | `avivops-container-restarts` | `13864507005300211662` | ERROR | `17344398727356126793` | filter, aggregation, `GT`, 60 s, missing data inactive; auto-close 1800 s. The API omits `thresholdValue` because it's 0 (the default) |
  | `avivops-left-running` | `3685052804821004748` | WARNING | `17344398727356126793` | filter, aggregation, `GT` 10 800, 60 s, missing data inactive; auto-close 1800 s |

  The project has exactly these 3 policies, all enabled, each linked to the one channel `AvivOps email` (type `email`, enabled).
- **Budget:** you checked the ₪70 budget's alert rules in the console and confirmed they're in place. This month's spend figure wasn't recorded; the last recorded figure is ₪40 (M9.3).
- **Anthropic spend limit and alert: skipped for now** (your choice). Until it's set, a runaway Anthropic bill is caught only by Anthropic's own billing emails, not by the GCP budget. Carried into the runbook.
- **Not verified yet:** that an alert actually sends an email. That's the M10.4 fire drill.

### M10.4: drills (you ran them, I verified read-only; 2026-12-15, UTC)
**Fire drill (free), passed on the second try.** A synthetic entry written through the Logging API (`entries:write`, log `avivops-drill`, resource `k8s_container` cluster/namespace/container `avivops`, pod `m10-drill`, `ERROR`, `"drill": true`).
- **Try 1, 08:51:18:** ingested and matched by the policy's exact filter, but **no alert opened** (none 16 min later). Nothing else explained it: the policy was enabled, linked, with no label extraction; no snoozes; no sink exclusions; no alerts at all, so the daily cap of 20 wasn't hit. The policy had been created at 08:48:13, **3 minutes before** the entry.
- **Try 2, 09:11:36** (the policy ~23 min old): alert `0.og8gyjbt1g05` on `avivops-error-logged` **opened at 09:12:39** (~1 min); you got the email ~5 min after the write, in the inbox. The alert closes on its own after 1 day (`autoClose`).
- **Conclusion:** the policy, the filter, the channel and email delivery work. A **new log-based policy needs some minutes before it evaluates entries**. I found no Google doc that states this delay; it's what we observed. Rule for the future: wait ~15 min after creating or editing a log-based policy before relying on it (runbook).

**Rollback rehearsal (paused path, < $0.002), passed.** From your laptop with `deploy/deploy.sh`:
- `--dry-run …:59461e6c75ad`: `dry run done; nothing was changed`.
- **Rollback to `59461e6c75ad`:** rollout Ready, `state after: paused`, back to 0. Pod `avivops-7b5cb7dbbf-q5m62` started 09:17:19 and drained at 09:17:24 with `dropped: 0`. Revision 8.
- **Roll forward to `5aa1878e9eb2`:** rollout Ready, paused, back to 0. Pod `avivops-6db875cc45-fk5d2` 09:19:27–09:19:33, `dropped: 0`. Revision 9. Both reused their earlier ReplicaSets (same pod template).
- **Afterwards:** `workload.sh status` → `paused` on `5aa1878e9eb2`; no pods, no Ingress, no forwarding rules. No WARNING or ERROR from either pod (the restart and uptime alerts weren't triggered: new pods, seconds of uptime).
- **Not rehearsed:** a live rollback (`rollout undo` with the LB up). It's for the certificate-renewal window, with the deferred live-path deploy.

### M10.5: runbook (2026-12-15)
[`runbook.md`](runbook.md), as decision 5:
- quick facts and dates (certificate renewal, E2E token, alerting pricing);
- what each alert means and what to do (including the ~15-minute delay seen in M10.4 for new log-based policies);
- status, resume and pause;
- deploy and rollback (as rehearsed);
- Logs Explorer queries;
- a table of 14 common failures;
- secret rotation per secret;
- redelivery;
- certificate and token renewal;
- the fire-drill command.

It links to `deploy/k8s/README.md` instead of repeating it, and notes that Anthropic has no spend limit yet.
- **Checked against the code:**
  - the log message field is `msg` (not `message`);
  - the job fields (`job_id`, `delivery_id`, `repo`, `pr`, `outcome`) and the rejection reasons are as named;
  - the dedupe records a delivery ID only once it's handled, so a redelivery after a 503 or while paused is accepted;
  - `--check-token` needs all four `E2E_*`/`AVIVOPS_URL` variables;
  - the secrets are mounted from `versions/latest` at pod start (a new version needs a new pod);
  - `gcloud monitoring policies update --policy-from-file` exists (GA);
  - the deploy step name is exact.
- Every relative link and anchor resolves. Docs only: 843 passed, `ruff check .` clean.
- **Not exercised:** the rotation procedures, a live `rollout undo`, and the log queries other than the ones run in M10.4.

### M10.6: main README (2026-12-15)
`README.md` rewritten around the current system:
- an intro (one engine, two front-ends);
- a **Mermaid architecture diagram**: webhook → HTTPS Ingress → FastAPI → worker queue → review job → engine → renderer → one PR comment, with Secret Manager, Artifact Registry, Cloud Logging + alerts, Anthropic, and `ci.yml` / `deploy.yml` → `e2e.yml`;
- how a review flows;
- a CI/CD and E2E table;
- pause/resume and running costs;
- security and data processors;
- service limitations;
- links to `docs/avivops/phase-1/` and the runbook.

**Kept:**
- the CLI usage, exit codes and measured cost;
- the engine's graph diagram and its how-it-works, design and limitations sections, word for word, one heading level down;
- the AI-tools section, with one added bullet on how AvivOps was planned and built.

Development now also covers the service locally, the E2E by hand and the CI checks.
- **CLI re-checked (free):**
  - `analyze_pr.py --help` → exit 0;
  - a missing PR file → exit 2, nothing written;
  - `ANTHROPIC_API_KEY=` (empty, so `.env` can't refill it) → exit 1 before any API call, nothing written.
- **Diagrams:** both render through mermaid.ink (as `graph.py` does). The new one is top-to-bottom: left-to-right was a 1600×230 strip. Inside the pod, Mermaid ignores `direction LR` because links cross the subgraph's border, so it's tall but legible.
- **Links:** all resolve except `docs/avivops/phase-2-backlog.md`, written in M10.7. The README isn't in `deploy.yml`'s paths, so it doesn't deploy by itself. 843 passed, `ruff check .` clean.

### M10.7: Phase 1 complete, docs and PR (2026-12-15)
- **The Phase 2 backlog was dropped** (your decision). Its README link now points to [architecture §9](02-architecture.md#9-phase-1-vs-future-extensions); the runbook had none. Earlier mentions in the plans stay as history.
- **Docs marked complete:**
  - the phase README (status, M10, this file and the runbook in the table, the open dates);
  - roadmap M10 (as built; the acceptance criteria as met; two rows in the testing table);
  - architecture: header, D11 as built, §5 (`deploy/monitoring/`, `runbook.md`);
  - checklist: C2 re-checked, **C10 done**, the Anthropic spend limit **not set**, the uptime check not used;
  - `deploy/k8s/README.md`: runbook and monitoring pointers, the rollback link.
- **After the merge (M10.8):** the PR changes `deploy/` (`monitoring/`, `k8s/README.md`), so the merge starts `deploy.yml` (an image of the same code; `deploy.sh` keeps the paused state) and then the automatic E2E (≈ $0.03).

### Carried forward from M10 (Phase 1 closes with these open)
- **From 2026-12-29, before 2027-01-28:**
  - resume for the **certificate renewal**;
  - the **live-path deploy** (open since M8);
  - a **live rollback** (`rollout undo`).
- **Before 2027-03-15:** renew the **E2E token** (runbook, checklist G8).
- **Anthropic spend limit and alert:** not set. The GCP budget doesn't cover it.
- **New log-based policies need some minutes** before they evaluate entries (M10.4). Wait ~15 min after creating or editing one.
- **Alerting pricing:** re-check from 2027-09-01, Google's earliest date for charges.
- **Still open from M9:**
  - `restore` on a cancelled run has not been observed live;
  - `deploy.sh`'s live path still uses a single HTTPS check;
  - the shared concurrency group lets a manual E2E replace a waiting deploy;
  - the live E2E covers only the happy path.

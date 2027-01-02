# 11 — M17 plan (Step B): representative changes, runbook, docs

> Written 2026-12-24 · **Status: done 2027-01-02.** Approved 2026-12-24, decisions 1–8 as written; decision 2 was changed on 2027-01-01 (the live tests then, the certificate renewal later; see M17.6).
> First branch: `avivops/m17-representative-changes` (from `main` at `2b00489`). Its first commit records M16.7 and M16.8.
> Kept proportionate for a solo project, as M12.0b–M16 were.

## Goal
Prove that configuration changes made only in GitHub reach the backend (matrix R1–R10 in [03](03-roadmap.md#representative-change-matrix)), then finish the runbook and docs. This closes Phase 2.

## Starting point (checked 2026-12-24, read-only and free)
- `main` = `2b00489`. 1036 tests pass, `ruff check .` clean.
- Workload `paused` as declared, image `2b004891ddb5`, release revision 4 `deployed`, no forwarding rules, no workflow running or queued.
- Certificate `ACTIVE`, issued 2026-12-14, expires 2027-01-28. A production plan says *No changes*.

## Findings
Plans were run locally with `-lock=false` in throwaway copies. Nothing was applied.

| # | Finding | Consequence |
|---|---|---|
| F1 | **The renewal date in our docs is wrong.** Google: renewal starts about 15 days before expiry for 45-day certificates, and 30 days only for 90-day ones ([source](https://docs.cloud.google.com/load-balancing/docs/ssl-certificates/google-managed-certs)). Ours is a 45-day one | It renews from about **2027-01-13**, not 2026-12-29 (decision 2) |
| F2 | **A revert can deploy nothing.** `changes` compares with the last *successful* run. After a failed deploy and its revert, the files are equal again, so `deploy/changed.sh` says "no" (simulated) | Harmless if Helm rolled back. But if the deploy failed *after* Helm succeeded (the HTTPS check), the bad release would stay, with a green run. The same goes for a half-applied Terraform change (decision 3) |
| F3 | **R9 can't work as written.** Terraform ignores labels it doesn't declare: our secrets carry the live label `app=avivops`, which isn't in the code, and the plan is empty | R9 changes a declared field instead (decision 6) |
| F4 | `allowedAccountIds: "0"` passes the schema and the 235 chart, workflow, script and infrastructure tests, but the service refuses to start with it | The R4 value (decision 4) |
| F5 | R5 + R6 plan as *2 to change*, R7 as *1 to change*, all in place | As the matrix expects |
| F6 | `github-terraform` holds `roles/container.clusterAdmin`, which includes `container.clusters.update` and `container.operations.get` | **It covers R7**; no bootstrap change. *Corrected 2026-12-24 (M17.3): not enough while the cluster has a node pool; `roles/compute.viewer` added in bootstrap* |
| F7 | Changing the cluster's location is refused, but the plan prints the control plane's address and CA certificate, and CI logs are public. Adding a `description` to the static IP is refused in the same way and prints only the public address | R8 uses the IP (decision 5) |
| F8 | At `DEBUG` the service adds one line per GitHub call (method, path, status, duration). No diffs, PR text or tokens; other libraries' loggers aren't configured | R1 is safe in production |

---

## Decisions (approved 2026-12-24)

### Decision 1 — Order, and what shares a PR
R10 is "infrastructure and app in one PR", so R7 and R1 together *are* R10. R1's way back travels with R2.

| PR | Contains | Expected | Evidence | Paid E2E |
|---|---|---|---|---|
| **A** | This plan, the fix of decision 3, the corrected renewal date | Deploy, revision 5 | Run, E2E | ≈ $0.03 |
| **B** | **R3**: uv 0.14.0 in the Dockerfile, `ci.yml` and `e2e.yml` | New image `:<sha12>` | Image tag in the cluster, E2E | ≈ $0.03 |
| **C** | **R5** `keepCount` 10 → 15, **R6** threshold 3 h → 4 h | Applied. **Deploy and E2E skipped: the first real proof** | The run's jobs; `describe` of both; same policy ID; `helm history` unchanged | none |
| **D** | **R8** (draft, never merged) | `infra / plan` red | The red check | none |
| — | **R9**: you change one field in the console, then a *drift* run | *drift* red, naming the repository | The run's summary | none |
| **E** | **R10** = **R7** maintenance window + **R1** `logLevel: DEBUG` | `infra-apply` first, then the deploy. The apply also removes R9's drift | Job order; cluster `describe`; the Deployment's env; DEBUG lines from the E2E's pod; next *drift* run green | ≈ $0.03 |
| **F** | **R2** `live: true`, **R1** back to `INFO` | Load balancer up, HTTPS stable | `status`, forwarding rules, E2E | ≈ $0.02 |
| **G** | **R4** the broken value | Deploy red, Helm back on the previous revision | `helm history`, measured outage, alert emails | none (the deploy failed) |
| **H** | The revert of G | A real deploy (decision 3), HTTPS 200 | Run, E2E | ≈ $0.02 |
| **I** | **R2** back: `live: false` | No Ingress, 0 pods, certificate kept | `status`, forwarding rules, certificate | ≈ $0.03 |
| **J** | Runbook, READMEs, results | Docs only: no workflow deploys | CI | none |

- PRs A–E don't need the live window. F–I are the window.
- R3 is an image change, not a change in `src/`. The path is the same (build, smoke test, push, Helm), and inventing a code change for the test adds nothing.
- C and E stay separate: C is the infrastructure-only proof, E the combined one.
- Results are recorded here after each PR, on a docs branch that becomes PR J.

**Cost:** six E2E runs, ≈ $0.16, plus ≈ $1 per day live. Expected total: under $4 for a window of up to three days.

### Decision 2 — One live window, from 2027-01-14
| Option | For | Against |
|---|---|---|
| **A. One window from Thursday 2027-01-14** (recommended) | R2, R4 and the renewal together, as you asked; two weeks before the expiry | Phase 2 closes in mid-January |
| B. R2 and R4 on 2026-12-29, the renewal in January | The matrix is done this year | A second window: two more PRs, two more E2E runs |

A window on 2026-12-29 alone would not renew the certificate.

**The sequence:** F → HTTPS stable → G → rollback → H → leave it alone → certificate renewed → I.
- R4 goes first, because every new pod restarts the uptime that `avivops-left-running` measures. Afterwards the pod runs undisturbed: **the email should come after 4 hours, not 3, which also proves R6 live.**
- Renewal needs the domain to reach the load balancer on port 443, which is why it can't happen while paused. Google gives no duration and says it can take days. I check `EXPIRE_TIME` when you ask.
- **Limit:** not renewed after 3 days → we look at the status together before paying for more.
- **If it expires anyway:** nobody is served while paused, but every E2E would fail. The way back is in the runbook (up to 60–90 minutes live).

### Decision 3 — Fix F2 before R4 (PR A)
In `deploy.yml`'s `changes` job: if the last completed run on `main` wasn't successful, apply and deploy everything, as a manual run does. One more API call, about five lines, plus tests.
- Then "roll back with a revert PR" is always true, and H is a real deploy.
- A cancelled run counts too. The worst case is one unnecessary deploy.
- *Alternative:* no code, a runbook rule "after reverting a failed deploy, run *deploy* by hand". Easy to forget during an incident.

### Decision 4 — R4: `allowedAccountIds: "0"`
It is one line in `values-production.yaml`, valid by its format, and the service exits at start. Nothing is exposed: a service that did start with it would let no account through. The deploy's smoke test uses its own settings, so the failure is first seen in the cluster, which is the point.

| Time | What happens |
|---|---|
| 0 | Helm applies it. `Recreate` stops the good pod: **the outage starts** |
| 0–5 min | The new pod keeps crashing. Helm waits for its 5-minute timeout |
| 5 min | Helm goes back to the previous revision; the good pod starts (about 2¼ min) |
| ≈ 7–8 min | HTTPS 200 again. The run is red; no E2E |

- **Before the merge:** HTTPS 200, nothing running, you at the keyboard. I poll `/healthz` every 5 seconds to measure the outage.
- **Expected emails:** `avivops-container-restarts`, probably `avivops-error-logged`. Webhooks in that window get a 502; only the sandbox and your own repositories are affected.
- **Putting Git right:** `main` still declares the broken value, so **no manual deploy in between**. Right after the rollback: GitHub's *Revert* button on G → PR H → CI → merge. H deploys a new image with the good value, and its E2E proves it.
- **If the rollback fails too:** merge H at once; it is the same fix.

### Decision 5 — R8: a `description` on the static IP
It looks harmless, but Google can't change it in place, so Terraform would replace the address (and with it DNS and the trusted-proxy setting).
- **Three locks against merging:** a draft PR titled *DO NOT MERGE*; the required check `infra / plan` is red and nobody can bypass it; and the apply on `main` would fail on the same `prevent_destroy`.
- I record the red check, then **you close the PR** and we delete the branch.
- The cluster case (F7) was refused locally, by `prevent_destroy` and by the plan guard.

### Decision 6 — R9: the image repository's description
- **You, guided, in the console:** Artifact Registry → `avivops` → *Edit repository* → change only *Description* (now `AvivOps service images`) → save. It affects nothing.
- **When:** after C is merged. If you do it on Sunday 2026-12-27, the scheduled weekly run on Monday (06:17 UTC) finds it by itself, and GitHub emails you. Otherwise: *Actions → drift → Run workflow*.
- PR E's plan then shows two updates, the cluster and the repository, and its merge removes the drift. This saves a separate deploy.

### Decision 7 — What stays afterwards
| Change | Afterwards |
|---|---|
| R5 `keepCount` 15 | **Stays.** Five more images to roll back to, for a few cents a month at most |
| R6 threshold 4 h | **Stays.** Fewer emails during a demo; a forgotten pause costs $0.04 more. The alert's text, its test and the docs change with it |
| R7 maintenance window, daily 01:00–05:00 UTC | **Stays.** Cluster upgrades happen at night. Google asks for at least 48 hours in 92 days, in blocks of at least 4 hours ([source](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/maintenance-windows-and-exclusions)) |
| R1 `DEBUG`, R4, R9 | Put back |

### Decision 8 — The final docs, and what closes Phase 2
**Runbook** (stays at `docs/avivops/phase-1/runbook.md`: the alert emails link to it; it loses "Phase 1" in its title):
- **New: infrastructure.** Changing it by PR; a red plan or a guard refusal; a failed or partial apply; drift (keep it or undo it); a state lock.
- **New: adding a secret**, the PR and then the first value; **rebuilding**, a link to the one list in 04 §6.
- **Changed:** rollback and "deploy red" with what R4 showed, including the measured outage; pause and resume by PR; the 4 h threshold.
- **Certificate:** the correct dates. After this renewal the next one is due about 45 days later, so this is a **recurring** task: a live window in the last 15 days, or accept the expiry and allow 60–90 minutes at the next resume.

**Main README:** Terraform, `infra.yml` and `drift.yml` are missing, and the limits still say "no Terraform". Add them, with the manual prerequisites and a link to Phase 2.
**Also:** 04 final, 03 and the phase-2 README done, `infra/README.md`, the chart README, and one status line in `docs/PLAN.md` §16 ("proposed" → "complete").

**Phase 2 is complete when:**
1. R1–R10 each have recorded evidence.
2. The workload is paused, the release is `deployed`, a *drift* run is green, and nothing is running.
3. PR J is merged.

The renewal is not a condition: if Google takes too long, it stays a dated runbook item.

---

## Subtasks

| # | Who | Subtask | When |
|---|---|---|---|
| **M17.0** | me | Commit this plan with your decisions | on approval |
| **M17.1** | me, then **you** merge | Decision 3 and its tests; the renewal date in the runbook, chart README and 04. PR A | from now |
| **M17.2** | **you**, then me, **you** merge | You comment `@dependabot rebase` on #32; I read *OIDC token available* and record it here and in 08 (S3). Then PR B; Dependabot closes #32 itself, or you do | after A |
| **M17.3** | me, **you** merge | PR C (R5, R6) | after B |
| **M17.4** | me, **you** close | PR D (R8) | any time |
| **M17.5** | **you**, guided, then me, **you** merge | R9 in the console, the *drift* run, PR E (R7, R1, R10) | after C |
| **M17.6** | me, **you** merge | The live window: PRs F, G, H, I | from 2027-01-14 |
| **M17.7** | me, **you** merge | PR J and the closing summary | after I |

Each code subtask: tests and ruff, one commit, a short report, then I wait for your "continue". I ask before every merge that costs something.

## Risks
- **R7 is rejected at the apply** (only the API checks it): `infra-apply` is red, the app deploy doesn't run, and we fix forward.
- **A forgotten live window:** ≈ $1 per day; `avivops-left-running` emails once per incident, and the budget alerts.
- **Another merge during the window** restarts the pod: none except G, H and I. Dependabot waits.
- **Dates:** the E2E token expires 2027-03-15, after all of this.

## Out of scope
Product changes; new IAM roles; a staging environment; `helm uninstall`; replacing or deleting any resource; renewing the E2E token (a runbook item).

---

## Results

### M17.1 — Decision 3 and the renewal date (2026-12-24)
- `changes` in `deploy.yml` now asks for the last *completed* run. If it succeeded, its commit is the base, as before. If it failed, was cancelled or doesn't exist, the base is empty, which both `changed.sh` already count as changed. **Simpler than planned:** one API call instead of two, with the same result.
- **Checked:** the step ran locally with the real `gh` and the real scripts (last run `2b00489`, *success*; this branch: nothing to apply or deploy at that point). In a scratch clone, a break and its revert: after a failed run → apply and deploy; after a successful run → neither. Not yet seen in GitHub Actions: PR A's merge runs the new query, and PR H is the first real revert.
- **To remember for PR C:** the skip is only proven if the run before it (PR B's) succeeded.
- The renewal date is corrected in the runbook, the chart README and 04. The old date also stands in 03 (the diagram), the phase-2 README (Q3 and the session rule) and the phase-1 README; PR J corrects those. Finished milestone plans stay as written.
- **Proven by PR A's merge** ([#37](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/37), `ad1621300bb9`): `changes` printed *last completed run: success 2b00489…*, *infra changed: no*, *app changed: yes* (`deploy.yml`). [deploy 51639481186](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51639481186) and [e2e 51639724658](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51639724658) passed. Release revisions 5 (deploy), 6 (the E2E's resume) and 7 (its pause, `deployed`); workload paused as declared; no forwarding rules. A merge after a *failed* run is still unproven until PR H.

### M17.2 — uv 0.14.0 (R3, PR B)
- **The OIDC question (08, S3) stays open.** *@dependabot rebase* was posted on #32 at 18:24 UTC on 2026-12-24. Until 18:50 there was no reaction, reply or commit, and GitHub reported no outage; the reason is unknown. GitHub's docs don't say whether `id-token: write` works for Dependabot runs. `infra.yml` handles both answers (08, decision 6), so nothing waits for it: the line is in the `infra / plan` log of any later Dependabot PR. Decided 2026-12-24: PR B doesn't wait.
- **One change beyond the three version pins:** `uv_build`'s range in `pyproject.toml` goes from `<0.14.0` to `<0.15.0`. With the old range, uv 0.14.0 doesn't use its bundled backend and downloads an unlocked `uv_build` from PyPI on every image build (seen by building the package without network). A new test ties the range to the Dockerfile's uv version.
- **R3 proven by PR B's merge** ([#38](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/38), `8c907e49bac4`, 2026-12-24): *app changed: yes* (`Dockerfile`, `pyproject.toml`), *infra changed: no*. [deploy 51653092771](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51653092771) passed and the cluster ran image `:8c907e49bac4` (before: `:ad1621300bb9`). [e2e 51653302967](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51653302967) passed on that image. Release revisions 8 (deploy), 9 (resume) and 10 (pause, `deployed`); workload paused as declared, no forwarding rules.
- Dependabot closed #32 itself, 2½ minutes after the merge (*"up-to-date now"*), and deleted its branch. So it does work here; only the rebase request got no answer.
- **For PR C:** the base is now `8c907e49bac4`, a successful run, and the release is at revision 10. After PR C's merge it must still be 10.

### M17.3 — Infrastructure only (R5, R6, PR C)
- **First attempt failed, nothing applied.** [#39](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/39) merged as `3cc42541f988` (2026-12-24). In [deploy 51658608020](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51658608020) the apply job stopped at its plan: *403, Required 'compute.instanceGroupManagers.list'*. Terraform needs it to read the cluster **while Autopilot has a node pool**: from the first pod until some hours after the last one (after a deploy and its E2E, the pools of 12-20 to 12-24 lived about 3 hours or more). M14's apply passed only because its node pool was created about a minute later. My finding F6 was wrong.
- **Why it mattered beyond PR C:** while live there is always a node pool. After R4's failed deploy, PR H would have run `infra-apply` first (decision 3), failed there, and never deployed the good value.
- **Fix** ([#40](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/40)): `roles/compute.viewer` for `github-terraform`, read-only, which `github-planner` already had. This departs from "no new IAM roles" (Out of scope); you approved it. You applied bootstrap from the green PR before its merge (1 to add; then *No changes*), and re-ran the failed jobs.
- **Second attempt passed, with the node pool still there**, so the role was the cause. *Re-run failed jobs* keeps the first attempt's `changes` result.

| Proof | Result |
|---|---|
| `changes` | base `8c907e49bac4` (*success*); *infra changed: yes*, *app changed: no* |
| `infra-apply` | *0 added, 2 changed, 0 destroyed* |
| R5 | `keep-most-recent`, `keepCount` 15 (before: `keep-10-most-recent`, 10). Renamed so the name doesn't depend on the number |
| R6 | threshold 14400 s (before: 10800), **same policy ID**, still enabled with its one channel |
| **Deploy skipped** | `deploy` skipped; release still at revision 10, image `8c907e49bac4`, paused |
| **E2E skipped** | [e2e 51663701741](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51663701741): *nothing was deployed: no E2E*; `e2e` and `restore` skipped |

- **The fix's own merge** (#40, `4ee32bdc5d6f`): [deploy 51664155511](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51664155511) passed at the first attempt, again with the node pool there. Base `3cc42541f988` (*success*); *infra changed: yes*, *app changed: no*; the plan said *No changes*; deploy and E2E skipped ([e2e 51664295348](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51664295348)); release still at revision 10, paused.
- **Not tested yet:** an apply while the workload is live (PR H).

### M17.4 — A forbidden change (R8, PR D)
- Draft [#41](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/41), *DO NOT MERGE*, 2026-12-24: one line, a `description` on `google_compute_global_address.avivops`. **Refused.** In [ci 51664990685](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51664990685) the check `infra / plan` is red at *Plan production*: *must be replaced*, *1 to add, 0 to change, 1 to destroy*, then *Instance cannot be destroyed* (`prevent_destroy`).
- `lint-test` and `image` are green, so only the plan sees the problem. GitHub shows the PR as blocked.
- **Which lock acted:** `prevent_destroy` failed the plan, so the plan guard behind it was skipped. The guard itself refuses replacements in the offline tests; it hasn't had to in CI.
- The public log was searched for certificates, email addresses and notification channels: none.
- You closed #41 unmerged and deleted its branch; the address is unchanged (`RESERVED`, no description).

### M17.5 — A manual change in the console (R9)
- Baseline: the last production plan (deploy 51664155511, after #40) said *No changes*. On 2026-12-24 at 22:00 UTC you changed the *Description* of the Artifact Registry repository `avivops` in the console, to *Changed by hand (R9)*.
- [drift 51674593796](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51674593796), started by hand: **red** at *Drift verdict* (*production differs from main*). It names only `google_artifact_registry_repository.avivops`, *1 to change*: the description, back to `AvivOps service images`. It applied nothing: the edited text is still live.
- **Still open:** PR E's merge must put the description back, and a *drift* run after it must be green. The weekly schedule itself wasn't used here (your choice: by hand instead of Sunday/Monday); its first scheduled run after this is Monday 2026-12-28, 06:17 UTC.

### M17.5 — Infrastructure and app in one PR (R10 = R7 + R1, PR E)
[#42](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/42), merged as `2cdfd3cd2343` on 2026-12-24 at 22:35 UTC.

| Proof | Result |
|---|---|
| **R10** order | [deploy 51679325045](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51679325045): `infra-apply` ended 22:36:18, `deploy` started 22:36:23; *0 added, 2 changed, 0 destroyed* |
| **R7** | `dailyMaintenanceWindow` 01:00 UTC, `PT4H0M0S`; same cluster (`createTime` 2026-12-14T13:27:41) |
| **R9**, second half | the description is `AvivOps service images` again |
| **R1** | `AVIVOPS_LOG_LEVEL=DEBUG` in the Deployment; during the E2E 19 DEBUG lines, all *github request* (`method`, `path`, `status`, `attempt`, `duration_ms`, `github_request_id`): no code, PR text or tokens |
| E2E | [51679573866](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51679573866) passed; two reviews, both `full` |
| Afterwards | release revisions 11 (deploy), 12 (resume), 13 (pause, `deployed`); paused, no forwarding rules |

- `DEBUG` stays until PR F puts `INFO` back. While paused nothing runs, so nothing is logged.
- **R9 is complete:** the second *drift* run, [51682195392](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51682195392) on `2cdfd3cd2343` (22:56 UTC), is green: *No changes*. Both runs were started by hand; the weekly schedule itself hasn't fired yet (first time Monday 2026-12-28, 06:17 UTC).

### M17.7, first part — The docs that don't need the live window (2026-12-25)
Written early, at your request; PR J still opens after the window.
- **Runbook:** new sections on infrastructure and adding a secret; deploy, rollback, pause and resume rewritten; the certificate is now a recurring task. READMEs, 03 and 04 updated, and the old renewal date corrected.
- **Found on the way: a PR that adds a new secret can't pass `infra / plan`.** The planner's permission check covers every declared secret, and Google answers with an empty list for one that doesn't exist. The tests also tie Terraform, the workflow and the chart to the same list, so it can't be split. 04 (N-6) said to add the value *after* the merge, which can't work. The runbook now has you create the secret first and the PR import it. **Checked offline only:** in a scratch copy `terraform validate` passed, and in the chart and infrastructure tests only those that list the secrets by name failed, as they should.
- **PR J starts the deploy workflow after all**, because it changes `infra/README.md`: a plan with *No changes*, no deploy, no E2E, no cost.

Left for the end of M17.7, done there: R4's outage and the renewal in the runbook, and "complete" in the phase-2 README, 03 and `docs/PLAN.md` §16.

### Before the live window (checked 2027-01-01, read-only)
- **The weekly drift schedule works:** its first scheduled run since M17.5, [52340988376](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/52340988376) on Monday 2026-12-28, is green (*No changes*). GitHub started it at 16:50 UTC, not 06:17: scheduled runs can be late.
- **Dependabot PRs get an OIDC token** (08, S3: closed): #43 was planned like any other PR.
- Unchanged since PR E: release revision 13 `deployed`, paused, image `2cdfd3cd2343`, no forwarding rules; certificate `ACTIVE`, still expiring 2027-01-28; the three alert policies enabled.
- PR F's and PR G's values pass the chart's schema and render as planned (1 replica and the Ingress; `INFO`; G with `"0"`).
- Two Dependabot PRs are open and green: #43 (`google-github-actions/auth` 3.1.0) and #44 (the Python base image). Each merge is a full deploy with an E2E, so they go in before 2027-01-14 or wait until after PR I.
- **#43 merged 2027-01-01** as `df668fb9b695`. [deploy 53197947541](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53197947541) passed: `github-terraform` planned *No changes*, and `github-deployer` pushed and deployed, both through the new action version. [e2e 53198148162](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53198148162) passed, two reviews, both `full`. Release revisions 14 (deploy), 15 (resume) and 16 (pause, `deployed`); paused, no forwarding rules.
- **#44 merged 2027-01-01** as `2ebd2d494d79`. [deploy 53200131999](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53200131999) passed (*infra changed: no*, so `infra-apply` was skipped), and so did [e2e 53200313677](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53200313677), two reviews, both `full`. Release revisions 17, 18 and 19 (pause, `deployed`); paused, no forwarding rules.
- **Starting point for PR F:** `main` at `2ebd2d494d79`, a successful run, release revision 19. No open PRs. Nothing else is merged before the window; new Dependabot PRs wait until after PR I.

### M17.6 — The live window, moved to 2027-01-01
**Decision 2 changed by you on 2027-01-01, from option A to a form of option B:** R2 and R4 run today, and Phase 2 closes without the certificate renewal. That needs its own live window from about 2027-01-13 and before 2027-01-28 (two more PRs, ≈ $0.05 more in E2E runs, plus the live time), and is a dated runbook task. The order stays F → G → H → I.
- **Lost by this:** a short window may not reach 4 hours, so the `avivops-left-running` email at the new threshold (R6, live) may only be seen in the renewal window. R6 itself is proven by the policy's settings.
- **Checked at 21:37 UTC, before PR F:** everything as in the starting point above; nothing running on GitHub or in the cluster; the nightly maintenance window starts at 01:00 UTC.

#### PR F — Live, and back to `INFO` (R2 first half, R1 back)
[#45](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/45), merged as `ebebaff8fff0` on 2027-01-01 at 21:50 UTC.

| Proof | Result |
|---|---|
| Deploy while paused → live | [deploy 53204951910](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53204951910): revision 20, HTTPS stable after 261 s; *infra changed: no* |
| **R2**, first half | 1 pod, the Ingress, two forwarding rules (80, 443) on the reserved address; `/healthz` 200, unsigned webhook 401, `http://` 308; the same certificate |
| **R1**, back | `AVIVOPS_LOG_LEVEL=INFO`; no DEBUG lines |
| E2E while live | [e2e 53205631131](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53205631131) passed in about a minute, two reviews, both `full`; `restore` skipped, still live |

#### PR G — The broken value (R4)
[#46](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/46), merged as `7694eba58f14` on 2027-01-01 at 22:27 UTC. `/healthz` was requested every 5 seconds from outside.

| Time (UTC) | What happened |
|---|---|
| 22:28:55 | Helm starts revision 21; `Recreate` stops the good pod |
| 22:29:02 | First 502: **the outage starts** |
| 22:29:22 | First crash: *AVIVOPS_ALLOWED_ACCOUNT_IDS must be comma-separated positive integers*; six starts in all, each one failed |
| 22:29:52 | `avivops-error-logged` opens |
| 22:33:58 | Helm's 5-minute timeout: revision 21 `failed`, revision 22 *Rollback to 20* |
| 22:34:09 | `avivops-container-restarts` opens |
| 22:34:22 | First 200: **down for 5 min 20 s**, 502 throughout |

- [deploy 53209321350](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53209321350) is red: *release avivops failed, and has been rolled back*. The E2E run was skipped. The old image and the correct value were back without anyone acting.
- **Shorter than planned** (≈ 7–8 min): the good pod was Ready in seconds, not 2¼ minutes, as its node and the load balancer were still there.
- CI was green on the PR, as expected (F4): only the running service can refuse this value.
- `main` declared the broken value for 55 minutes, until PR H: the revert was first thought merged when it hadn't been created. Nothing deployed in between, so there was no second outage. After a revert, check that the PR says *Merged*.

#### PR H — The revert, after a failed run
[#47](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/47), merged as `a138c96dc548` on 2027-01-01 at 23:22 UTC.

| Proof | Result |
|---|---|
| **Decision 3**, live for the first time | `changes`: *last completed run: failure 7694eba…*, then *infra changed: yes*, *app changed: yes* (*no base to compare with*) |
| Terraform while live | [deploy 53215717111](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53215717111): `infra-apply` passed with a node pool present, *No changes*. An apply that changes something while live is still unseen |
| A deploy live → live | revision 23, a new image, `allowedAccountIds` correct; `/healthz` failed for 35 s (23:24:20 to 23:24:55) |
| E2E while live | [e2e 53216013104](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53216013104) passed, two reviews, both `full` |

#### PR I — Paused again (R2 second half)
[#48](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/48), merged as `10c09eecc11a` on 2027-01-01 at 23:51 UTC. The service had been live for two hours.

| Proof | Result |
|---|---|
| Live → paused by PR | [deploy 53218880294](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53218880294): revision 24, *infra changed: no* |
| E2E from paused | [e2e 53219199068](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/53219199068) passed, two reviews, both `full`; `restore` paused it again |
| **R2**, second half (00:03 UTC) | 0 pods, no Ingress, no forwarding rules or backend services; revision 26 `deployed`. Kept: the certificate (`ACTIVE`, 2027-01-28), the reserved address, the DNS record |

### M17.7 — PR J and the end of Phase 2 (2027-01-02)
**R1–R10 each have recorded evidence above.** The workload is paused, the release is `deployed` and nothing is running. The last drift runs were green (by hand 2026-12-24, scheduled 2026-12-28), and no infrastructure code has changed since, except the login action's version in `infra.yml`; Terraform planned *No changes* again in PR H. PR J's merge plans once more.

**Cost of M17:** ≈ $0.30, estimated: eight E2E runs and about two hours live.

**Not seen in M17, and accepted:**
- the certificate renewal, and the `avivops-left-running` email at 4 hours: both in the renewal window (runbook);
- an apply that changes infrastructure while live;
- adding a secret by the new steps.

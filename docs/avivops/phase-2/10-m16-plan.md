# 10 — M16 plan (Step B): Helm in CI (adoption, `deploy.sh` removed)

> Written 2026-12-24 · **Status: approved 2026-12-24, decisions 1–11 as written** (decision 11 includes downloading `rancher/k3s` for the local rehearsal). **M16 complete 2026-12-24.**
> Branch: `avivops/m16-helm-in-ci` (from `main` at `58e4b46`). Its first commit records M15.5.
> Kept proportionate for a solo project, as M12.0b–M15 were.

## Goal
A merge deploys with `helm upgrade` and applies the state declared in Git. Helm takes over the objects that already run, without recreating any of them. `deploy.sh` and `deploy/k8s/` go.

Acceptance (roadmap M16): no `kubectl apply` in any workflow or script; a merge deploys through Helm; the E2E is green; `helm history avivops` shows the adoption and the merge's revisions; the objects' UIDs are the same as before.

## Starting point (checked 2026-12-24, read-only and free)
- PR #35 merged as `58e4b46d43c6`; its deploy and E2E passed; workload `paused` on that image, no forwarding rules. 983 tests pass, `ruff check .` clean.
- Seven live objects to adopt, all last written by `kubectl apply`: ServiceAccount, SecretProviderClass, Deployment, BackendConfig, Service, ManagedCertificate, FrontendConfig. No Ingress while paused. No Helm release yet.
- The certificate is `ACTIVE` and expires 2027-01-28.

## Findings
Sources: Helm 4.3.3 `--help` and source (tag `v4.3.3`), the Helm docs' `helm upgrade` and `helm rollback` pages, kubectl's `apply` source (v1.36), and read-only calls to the cluster. "Dry run" = the API server evaluates the change and stores nothing.

| # | Finding | Consequence |
|---|---|---|
| F1 | `--rollback-on-failure`, `--wait`, `--take-ownership` and `--force-conflicts` exist in 4.3.3. `--wait` alone means `watcher`; without it Helm waits only for hooks | The flags of D21 hold |
| F2 | Helm 4 applies **server-side** by default, as field manager `helm` | Fields have owners, and a change to a field that someone else owns is a conflict |
| F3 | Server-side diff of the paused chart with the running image: the only difference is the certificate's `keep` annotation | The adoption changes metadata only |
| F4 | The same diff with **another** image tag fails: *conflict with "kubectl-client-side-apply" … image* | **Adopted naively, the adoption passes and the merge's deploy fails.** Helm migrates only its own old fields, not kubectl's |
| F5 | A field that kubectl still co-owns also stays on the object after the chart drops it | Forcing conflicts isn't enough. kubectl's ownership must go (decision 2) |
| F6 | If a **first install** fails with `--rollback-on-failure`, Helm **uninstalls** the release. That would delete every adopted object except the certificate | Never use that flag for the adoption |
| F7 | Helm patches the Deployment first and deletes the Ingress last, and doesn't wait until the Ingress is gone | A pause must wait for that itself; the load balancer took 1 min 43 s to go today |
| F8 | A release left `pending-…` by a killed job refuses every further upgrade | The E2E's restore needs a fallback (decision 5) |
| F9 | After an E2E the history also holds revisions with `live: true` | `helm rollback` to a wrong revision would start the load balancer (decision 8) |
| F10 | On `workflow_run`, a checkout takes `main`'s newest commit, not the deployed one | `e2e.yml` must check out the deployed commit to read its `live` |

---

## Decisions (approved 2026-12-24)

### Decision 1 — The deploy command
In `deploy.yml`, instead of `deploy/deploy.sh "$IMAGE"`:

```bash
helm upgrade --install avivops deploy/helm/avivops -n avivops --create-namespace \
  -f deploy/helm/values-production.yaml --reset-values --set-string image.tag="$TAG" \
  --force-conflicts --rollback-on-failure --wait --timeout 5m --description "deploy $TAG"
```

- **`--set-string`**, because an all-digit tag would become a number (M15 F5).
- **`--force-conflicts`**: Git wins over a manual `kubectl scale` or `edit` (D22). Without it, such drift would fail the deploy instead of being corrected.
- **`--reset-values`**: only Git's values count, never the last release's.
- **`--timeout 5m`** as `deploy.sh` has today, not D21's 10: a cold start takes about 2½ minutes, and a rollback can use the timeout a second time.
- `--install` and `--create-namespace` only matter on a rebuilt cluster. There F6 is harmless, because nothing existed before.
- Then `deploy/workload.sh verify` (decision 5). Job timeout 30 → 40 minutes: a first `live: true` waits up to 15 for HTTPS.
- Helm comes from the `azure/setup-helm` step of `ci.yml`, same SHA and version; the version test covers every workflow that uses it.

While paused, a deploy no longer starts a pod (D22). The smoke test before the push and the E2E after it prove the image.

### Decision 2 — The adoption: two commands from your laptop, paused
Run right before the merge, with the PR green and no workflow running or queued.

| Step | What | Changes the cluster? |
|---|---|---|
| 1 | Record each object's UID, `spec`, generation, annotations and field owners, the ReplicaSets, and the certificate's name | no |
| 2 | Read the running tag from the cluster; server-side diff of the chart: only `keep` may appear | no |
| 3 | **Move ownership from kubectl to Helm:** `helm template … \| kubectl apply --server-side --field-manager=helm -f -`. kubectl's own migration, meant for this. It also removes the old `last-applied` annotation | metadata only |
| 4 | Check that `kubectl-client-side-apply` owns nothing, and that a diff with **another** tag no longer conflicts (F4) | no |
| 5 | `helm upgrade --install … --take-ownership --dry-run=server` | no |
| 6 | **The same without `--dry-run`**, with the running tag, `--wait`, and **neither** `--rollback-on-failure` (F6) **nor** `--force-conflicts` (a conflict here should stop us) | labels, annotations, one release Secret |
| 7 | Compare with step 1 | no |

- **`--take-ownership` instead of labelling by hand** (a change from D21): Helm adds the same label and two annotations itself, as their owner. The check it skips protects against taking over another release's objects; here step 2 lists all seven. *Alternative:* `kubectl label` and `annotate`, seven objects each, leaving kubectl as an extra owner.
- **Proof that nothing was recreated:** same UID and creation time for all seven; the same `spec`, field by field; the same ReplicaSets and Deployment revision; the same generation for everything but the Deployment, whose generation also rises when only its annotations change (*corrected in M16.2*); the Service's NEG and BackendConfig annotations identical; the same Google certificate, `ACTIVE`, same expiry; 0 pods; no forwarding rules.

**The way back**

| If it fails | Then |
|---|---|
| at steps 1–5 | Stop. Nothing depends on Helm yet; `main` still deploys with `deploy.sh`, which works on the objects as they are after step 3 |
| at step 6 or 7 | Delete only Helm's **record**: `kubectl -n avivops delete secret -l owner=helm,name=avivops`. **Never `helm uninstall`**, which deletes the objects. The leftover labels do no harm. Then stop, or fix and repeat |
| in the merge's deploy | Fix forward, or revert the PR, which brings back `deploy.sh`; delete the record as above |

### Decision 3 — No old deploy between the adoption and the merge
- You are the only one who merges, so this is a checklist, not a mechanism: PR green → `gh run list` shows nothing running or queued → adoption (about 10 minutes) → merge at once. No other merge, no manual *deploy* or *e2e* run. #32 waits.
- If an old deploy ran anyway, nothing is lost: it would put kubectl back as an owner, and we would repeat steps 3 and 4.
- *Alternative:* disable `deploy.yml` meanwhile. It must be enabled again before the merge, or the merge deploys nothing: a worse trap than the one it closes.

### Decision 4 — What `github-deployer` may do: unchanged
- `roles/container.developer` includes create, get, list, update and delete for Secrets (Helm's release records), Deployments, Services, Ingresses, ServiceAccounts and the custom resources, plus creating a Namespace. **No new role.**
- It applies to the whole cluster, as in Phase 1. Limiting it to one namespace needs in-cluster RBAC that somebody must own and rebuild, for a cluster with one workload. Not worth it here.
- Release Secrets hold the chart, the values and the rendered manifests: **names** of secrets, never values. Tests already keep secret-looking text out of the chart. `--history-max` stays at Helm's default, 10.
- **Not proven live before the merge:** the identity only works from `main`, and the API server's access-review call doesn't reflect Google IAM (it denies even what works today). Helm's first call reads the release Secrets, so a missing permission fails before anything changes.

### Decision 5 — `workload.sh` on Helm
| Command | Does |
|---|---|
| `status` | as today, from the cluster |
| `declared` *(new)* | prints `live` or `paused` from `values-production.yaml`; anything but exactly `live: true` or `live: false` is an error |
| `resume` | `helm upgrade --reuse-values --set live=true --force-conflicts --rollback-on-failure --wait --timeout 5m`, then today's stable-HTTPS wait. Without a release it refuses |
| `pause` | the same with `live=false` and **no** rollback (that would go back to live), then waits until the Ingress is gone |
| `verify` *(new)* | after a deploy: Git says live → the stable-HTTPS wait; paused → wait until the Ingress is gone. Then the state must equal `declared` |

- **Pause must work even if Helm can't** (F8), because a running load balancer costs money: if Helm fails, `pause` deletes the Ingress and scales to 0 with `kubectl`, then **exits with an error**, so the job is red and the release gets repaired.
- `--reuse-values` keeps the deployed image and settings. The templates come from the checkout, so run it by hand only from an up-to-date `main`; the script's help says so.
- Small behaviour change (F7): the pod now stops a moment before the Ingress goes. A webhook in that moment gets a 502 instead of no connection; either way GitHub's *Redeliver* recovers it.

### Decision 6 — `e2e.yml`
- **State from Git:** check out the deployed commit (`workflow_run.head_sha`; on a manual run, `main`) and use `workload.sh declared`. The cluster must match, otherwise the job stops as it does today for `break`.
- Git says paused → resume, E2E, `restore` pauses again. Git says live → the E2E only.
- **Skipped if nothing was deployed:** the `state` job looks up whether the triggering run's `deploy` job ran (permission `actions: read`). Manual runs always test.
- Helm is installed before the resume, so an unreachable download fails before the load balancer costs anything.

### Decision 7 — Deploy only when the app or the chart changed (D20)
- New `deploy/changed.sh BASE HEAD`, a sibling of `infra/changed.sh`: `src/`, `pyproject.toml`, `uv.lock`, `Dockerfile`, `.dockerignore`, `deploy/` (without `deploy/monitoring/` and `*.md`) and `deploy.yml`.
- **The base is the last *successful* `deploy.yml` run on `main`**, not the commit before the push. Otherwise a failed or replaced deploy, followed by an infrastructure-only merge, would never be deployed. `infra/changed.sh` gets the same base, which closes the same gap from M14. One API call; `changes` gets `actions: read`.
- No earlier run found, or a manual run → deploy. An API or git error → fail, never "no change".
- An infrastructure-only merge then builds nothing and runs no E2E, which saves about $0.02 and 10 minutes. The running tag is the last commit that changed the app.

### Decision 8 — Rollback
- **Normal:** a revert PR.
- **Emergency:** `helm upgrade … --reuse-values --set-string image.tag=<older>`, which changes only the image. Not `helm rollback`, because of F9.
- **`helm rollback`** is only for a release stuck in `pending-…`: to the last `deployed` revision, after checking its `live` value. The `--description` texts make the history readable.

### Decision 9 — Rebuilt cluster: always start paused
Helm creates the custom resources after the Deployment and the Ingress (M15 F8). With `live: false` there are no pods and no Ingress, so the order doesn't matter; `live: true` follows as a second PR, when everything exists. That is already the order in 04 §6. **A rule in the docs, no code.**

### Decision 10 — What goes, and where its checks go
| Removed | Replaced by |
|---|---|
| `deploy.sh`, `test_deploy_script.py` | Image format: the chart's schema. HTTPS check: `verify` and its tests. Keeping the cluster's state: obsolete (D22) |
| `deploy/k8s/*.yaml`, `test_chart_equivalence.py` | The chart and `test_helm_chart.py`, which already scans the chart's files for secret-looking text. The Namespace check is obsolete |
| `deploy/k8s/README.md` | Operations (deploy, E2E, pause, costs, rebuild) move to the chart README |

- `test_workflows.py` reads the image repository and the App client ID from `values-production.yaml`.
- `test_workload_script.py` uses `60-ingress.yaml` only as a path in the expected `kubectl` commands. It goes with those commands; the tests get a fake `helm`.
- `test_infra_ci.py` names `deploy/k8s/30-deployment.yaml` as a sample path: replaced by a chart path.
- Phase 1's plans stay as history. Its **runbook** is in daily use, so its deploy, rollback, pause and certificate sections are updated now; M17.2 does the full revision.

### Decision 11 — A local rehearsal first
Everything the live adoption relies on, tried in a throwaway Kubernetes on your laptop: a `k3s` container in Docker, with the four custom resource definitions copied read-only from the cluster. Free, offline from GCP, deleted afterwards.
- It covers: create the objects with `deploy.sh`'s method → the adoption's steps 3–7 → a deploy with a new tag → dropping a variable from the chart → a failing rollout and its rollback → a stuck release and the pause fallback.
- **Needs your OK to download `rancher/k3s`** (Docker Hub, roughly 250 MB; nothing is installed on the Mac).
- *Alternative:* skip it. The findings come from source code and dry runs, but F5, F6 and F8 would first be seen in production.

---

## Subtasks

| # | Who | Subtask |
|---|---|---|
| **M16.0** | me | Commit this plan with your decisions |
| **M16.1** | me | `workload.sh` on Helm and its tests (decision 5) |
| **M16.2** | me | The rehearsal (decision 11); findings recorded here, corrections before going on |
| **M16.3** | me | `deploy.yml`, `deploy/changed.sh`, tests (decisions 1, 7) |
| **M16.4** | me | `e2e.yml`, tests (decision 6) |
| **M16.5** | me | Removals and moved tests (decision 10) |
| **M16.6** | me | Docs: chart README, main README, runbook, 02 (D20–D23), 03, 04, phase-2 README. Search the diff for personal data and secrets. Push, one PR, check its CI |
| **M16.7** | **you**, guided | The adoption (decisions 2, 3), one command at a time |
| **M16.8** | **you**, then me | Merge right after. I check read-only: deploy, E2E, `paused`, `helm history`, UIDs, certificate. Then the M17 prompt; the results go into M17's first commit |

After each code subtask: tests, ruff and a mutation check, one commit, a short report, then I wait for your "continue".

## Also open
- **Dependabot #32** (uv 0.13.15 → 0.14.0). A rebase makes the new `infra / plan` check run, and I then read its "OIDC token available" line (08, S3). **It can't be merged as it is:** a test requires the uv version in `ci.yml` and the Dockerfile to be equal, and Dependabot changes only the Dockerfile. So: you comment `@dependabot rebase` at any time, I read the line, and the uv update is a small PR of its own after M16.
- **Certificate:** M16 doesn't wait for the renewal window. Phase 2's `live: true` test (M17, R2) from 2026-12-29 on is the live window, well before 2027-01-28.
- **E2E token:** expires 2027-03-15; unchanged.

## Cost
Free up to the merge; the adoption starts no pod and no load balancer. The merge's E2E: about $0.02.

## Risks
- **The merge's deploy fails after the adoption:** the workload is paused, so nobody notices an outage; way back in decision 2.
- **`get.helm.sh` is down during `restore`:** the pause then falls back to `kubectl` and the job is red (*improved in M16.4*). If that fails too: `deploy/workload.sh pause` by hand; `avivops-left-running` fires after 3 hours.
- **A change in Helm's behaviour:** the version is pinned and tested to be the same locally and in CI.

## Out of scope
Setting `live: true` and the change matrix (M17); the uv update; new IAM roles; anything in `infra/` except the base passed to `infra/changed.sh`.

---

## Implementation notes

### M16.1: `workload.sh` on Helm (me, 2026-12-24)
- `resume` and `pause` go through `helm upgrade --reuse-values --set live=…`; `declared` and `verify` are new; the stable-HTTPS wait is unchanged and shared by `resume` and `verify` (decision 5).
- `pause` tries Helm first. If that fails it deletes the Ingress and scales to 0 with `kubectl`, and still exits 1. A dry run never falls back.
- `declared` accepts only one top-level `live: true` or `live: false` (a comment may follow); `live: yes`, `"true"` or two lines are errors, before any cluster call.
- Tests use a fake `helm`, and check that every flag used exists in the pinned Helm's `upgrade --help`. 26 deliberate faults, all caught; 1007 passed, `ruff check .` clean.
- Tried live, reads only: `status`, `declared` and `verify` (paused, as declared). `resume` and `pause` need the release, so they are first run in the rehearsal (M16.2). Until the adoption, an emergency pause uses `main`'s version of the script.

### M16.2: the rehearsal (me, 2026-12-24)
A throwaway k3s v1.36.6 in Docker (the live cluster's Kubernetes version) with the four CRDs copied from it, its own kubeconfig, and the branch's real scripts, manifests and chart. Only the pod was changed: no secrets volume, a stand-in web server, a short grace period. Container and image removed afterwards.

| Tried | Result |
|---|---|
| Adoption without step 3 (F4) | The adoption passes; the next deploy fails with the same conflict as the live dry run |
| The way back: delete the release Secrets, run `deploy.sh` | Works; the leftover Helm labels don't disturb it |
| The adoption, steps 1–7 | Same UIDs and `spec`; `kubectl-client-side-apply` owns nothing after step 3; a new tag no longer conflicts |
| Paused deploy; drift (`kubectl scale`); a variable dropped from the chart (F5) | Deployed; put back to 0; the variable is gone from the object |
| Live deploy of a missing image | Not Ready within the timeout → rolled back to the previous image, exit 1 |
| `live: true` → `false` with a slow Ingress deletion (F7) | Helm returns at once; `verify` waits until the Ingress is gone |
| `resume`, `pause` | Work against a real release. A failing `resume` ends paused |
| `helm` killed during an upgrade (F8) | Release `pending-upgrade`; `pause` falls back to `kubectl`, ends paused, exits 1; a deploy is refused until `helm rollback` to the last `deployed` revision, then works |
| First install failing with `--rollback-on-failure` (F6) | **Everything deleted except the certificate.** The flag stays out of the adoption |

- **Two corrections:** the Deployment's generation can't prove "nothing changed" (decision 2), and a failed live deploy means an outage until the rollback (03, R4). The commands themselves needed no change.
- **Not covered by a local cluster:** Google IAM, the load balancer, Autopilot's changes to the pod, and the secrets volume.

### M16.3: `deploy.yml` through Helm (me, 2026-12-24)
- The deploy step is decision 1's command, followed by `deploy/workload.sh verify`; Helm is installed before the build. Job timeout 40 minutes.
- New `deploy/changed.sh`. The `changes` job compares with the last successful `deploy.yml` run for both the infrastructure and the app, and the deploy runs only if the app or the chart changed (decision 7).
- `changes` can't read as "no change" by accident: the tests run its script for real with a fake `gh`, including an API error and a git error, and both fail the job.
- The query for the last successful run was tried against GitHub: it returns `58e4b46`, the running image. The rest is first proven by the M16 merge.
- 31 deliberate faults, all caught; 1043 passed, `ruff check .` clean.
- Until `e2e.yml` changes too (M16.4), an infrastructure-only merge would still start the E2E; both land in the same PR.

### M16.4: `e2e.yml` (me, 2026-12-24)
- The state comes from `workload.sh declared` at the deployed commit, and the cluster must match it; every job checks out that commit (decision 6).
- The `state` job looks up the triggering run's `deploy` job: *success* → E2E; *skipped* → the run ends green without cost; anything else, or an API error → red. The query was tried against two real runs.
- Helm is installed before the resume. In `restore` a failed Helm download isn't fatal: `workload.sh pause` then falls back to `kubectl` and the job is red.
- `test_workflows.py` now reads the image repository and the App client ID from `values-production.yaml` (planned for M16.5).
- 19 deliberate faults, all caught; 1056 passed, `ruff check .` clean. The workflow first runs after the M16 merge.

### M16.5: the old path removed (me, 2026-12-24)
- Gone: `deploy/deploy.sh`, `deploy/k8s/` and their two test files (20 tests, each covered elsewhere or obsolete as decision 10 lists). The equivalence test passed until the last commit before its removal.
- `test_workload_script.py`'s use of `60-ingress.yaml` already went in M16.1, the two reads in `test_workflows.py` in M16.4.
- New test: no script or workflow applies, creates or replaces objects with `kubectl`, or contains `helm uninstall` or `--take-ownership`.
- The operations part of `deploy/k8s/README.md` is now in the chart README, rewritten for Helm, with two new sections: rolling back and repairing a stuck release.
- 1036 passed, `ruff check .` clean. The main README and the runbook still name the old files until M16.6.

### M16.6: docs and PR (me, 2026-12-24)
- Main README, runbook (status, deploy, rollback, failures, certificate), chart README, 02 (D20–D23), 03, 04 and the phase-2 README describe the Helm path. Phase 1's plans are unchanged; its README says where `deploy.sh` and `deploy/k8s/` went.
- Also corrected in the runbook: alert policies change through a PR since M14, not with `gcloud`.
- **The PR must not be merged before the adoption (M16.7).** M16.8's results are recorded in M17's first commit.

### M16.7: the adoption (you, guided, 2026-12-24)
Decision 2's steps, with the PR green and nothing running or queued. Release `avivops`, revision 1.
- All seven objects kept their UID, creation time and `spec`. The Deployment's generation went from 49 to 51 (annotations only). The certificate is unchanged.

### M16.8: the merge (you, then me, 2026-12-24)
[PR #36](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/36), merged as `2b004891ddb5`.

| Run | Result |
|---|---|
| Deploy [51610397693](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51610397693) | Success in 1 min 24 s. Base `58e4b46`; infrastructure changed: no, app changed: yes. Revision 2. No missing role for `github-deployer` |
| E2E [51610641183](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51610641183) | Success in 8 min 9 s. Pod Ready after 134 s, HTTPS stable 163 s later, reviews after 10.8 s and 10.7 s. Revisions 3 (resume) and 4 (pause) |

Checked again at the start of M17, read-only: `paused` as declared, revision 4 `deployed`, no forwarding rules, certificate `ACTIVE` until 2027-01-28, nothing running. **M16's acceptance criteria are met.**

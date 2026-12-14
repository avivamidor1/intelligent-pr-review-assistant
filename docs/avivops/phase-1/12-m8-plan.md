# 12 — M8 plan (Step B): CI/CD with GitHub Actions

> Written 2026-12-14 · **Status: approved 2026-12-14** (decisions 1–14 as proposed).
> Branch: `avivops/m8-cicd` (from `main` at `6a721cc`).

## Goal
Every pull request is linted, tested and its image is built and smoke-tested, all free and offline. Every merge to `main` that changes the service is built, pushed to Artifact Registry as `:<commit SHA>` and deployed to GKE **without changing whether the workload is paused or live**, then verified. GitHub holds no Google key: Actions authenticates through Workload Identity Federation, restricted to this repository, `main` and the deploy workflow.

Deliverables: a pinned ruff rule set with the current findings fixed; `.github/workflows/ci.yml` and `deploy.yml`; a container smoke-test script; a state-preserving deploy script; base images pinned by digest, with Dependabot updates; WIF, a deploy service account and repository settings (yours, guided); the recorded first runs; updated docs.

## Starting point (checked 2026-12-14, read-only)
- `main` = `origin/main` = `6a721cc`; working tree clean. The repository is **public** (`avivamidor1/intelligent-pr-review-assistant`, repository ID `1451926991`), so standard GitHub-hosted runners are free. No `.github/` directory exists yet.
- `uv run pytest`: **697 passed in ~10 s with an empty environment** (`env -i`), so CI needs no secrets or variables. M8.2 repeats this from a clean clone, to be sure no test reads the local `.env`.
- `ruff` 0.17.7 (locked). With no config, `ruff check .` uses ruff's built-in default rule set, which in this version is broad (~460 rules) and reports **24 findings**. The roadmap's "23" was counted with an earlier set. The default set can change with every ruff release, which is why it gets pinned (M8.1). `ruff format --check` would reformat 50 files and is **not** part of M8.
- Workload **paused** (Ingress deleted, `replicas: 0`). `30-deployment.yaml` still holds the M6 tag `ef5a8ee13eb3`.
- `roles/container.developer` (read with `gcloud iam roles describe`) includes everything the deploy needs: namespaces get/create/update, Deployments get/update/updateScale, Ingress create/delete, custom resources (`thirdPartyObjects` create/update, for the BackendConfig, ManagedCertificate, FrontendConfig and SecretProviderClass), `pods.portForward`.
- Local kubectl is now 1.37.4.

## What I checked in the action docs today
- `google-github-actions/auth@v3` and `get-gke-credentials@v3` are current. The auth action supports Direct WIF (its "preferred" mode) and WIF through a service account. **An OAuth access token, which `docker login` to Artifact Registry needs, requires a service account**, so we use **WIF through a service account**, as checklist C9 already says.
- The auth README says to always set an attribute condition on the provider, and that claims must be mapped to attributes before a condition can use them. Workflows need `permissions: id-token: write, contents: read`.
- `get-gke-credentials` needs `roles/container.clusterViewer` at least (`container.developer` includes it) and exports `KUBECONFIG`.

## Who does what
Same as M6–M7. **You** run every command that creates or changes a cloud or GitHub-settings resource (WIF pool and provider, service account, IAM bindings, the Artifact Registry cleanup policy, repository settings), in your own terminal or browser. I give you the exact commands, what each does and what it costs. **I** write the code, workflows, tests and docs, and run only free, read-only checks (`describe/list`, `gh api` GETs, `kubectl get`, `kubectl apply --dry-run=server`, reading workflow logs). **A pushed commit or a merge that triggers `deploy.yml` changes the cluster**, so I ask before any push that would trigger it.

## Decisions (for your approval)

1. **Ruff rule set: `select = ["E4", "E7", "E9", "F", "I", "UP", "B", "SIM"]`**, `target-version = "py312"`, no `line-length` rule (E501 would flag 1,764 lines). That's ruff's classic base (syntax errors, pyflakes) plus import sorting, pyupgrade, bugbear and simplify: rules that catch bugs or dead code, not style. Today it finds **13**: 7 import-sorting (autofix), 3 UP047 (generic functions in `llm.py` → PEP 695 syntax; same behaviour), 2 B905 (`zip()` in tests → `strict=True`, since each pair must match), 1 SIM115 (`cli.py:124`, a false positive: the temp file is closed by a later `with`; kept with `# noqa: SIM115` and a reason). The stale `noqa` comments in `tests/test_pipeline.py` stay (RUF isn't selected, so they're harmless). CI runs `ruff check .` on the **whole repository**, not only `src/avivops`. *Alternatives:* pin today's ~460-rule default (24 findings, mostly noise like unicode-quote warnings, and a long list to maintain), or the minimal `E4,E7,E9,F` (0 findings; too weak to be worth a CI step). The engine files touched are lint-only rewrites, no behaviour change; the 158 engine tests cover them.
2. **Two workflows; `deploy.yml` reuses `ci.yml`.**
   - `ci.yml`: `pull_request` (to `main`), `workflow_dispatch`, and `workflow_call`. Job **`lint-test`**: checkout, `astral-sh/setup-uv` (uv 0.13.6, as in the Dockerfile), `uv sync --frozen`, `uv run ruff check .`, `uv run pytest`. Job **`image`**: `docker build --platform linux/amd64` and the smoke-test script (decision 6). No secrets, `permissions: contents: read`; a PR's runs are cancelled when a newer commit is pushed to it.
   - `deploy.yml`: `push` to `main` (with the paths filter of decision 4) and `workflow_dispatch`. Job `ci` calls `ci.yml`; job `deploy` needs it, so **a failing test or smoke test blocks the deploy** in the same run. No separate `push` trigger in `ci.yml`, so `main` isn't tested twice.
3. **Deploys keep the paused or live state (the M7 carry-forward).** `deploy/deploy.sh <image>` (called by `deploy.yml`, and runnable by hand) does:
   1. Read the state: the Deployment's current `replicas` (0 if it doesn't exist) and whether the Ingress exists.
   2. Apply every manifest **except** `30-deployment.yaml` and `60-ingress.yaml`.
   3. Apply the Deployment with the new image: `kubectl set image --local -f deploy/k8s/30-deployment.yaml avivops=<image> -o yaml | kubectl apply -f -`. The file says `replicas: 1`, so the pod starts. **One rollout**, straight to the new image. *Rejected:* `kubectl apply -f deploy/k8s/` followed by `kubectl set image` on the live object. With `Recreate` that means two restarts, and the first one starts the **old** tag from the file.
   4. Apply `60-ingress.yaml` **only if the Ingress already existed**. CI never creates or deletes the load balancer.
   5. `kubectl rollout status --timeout=5m`. The readiness probe is `GET /healthz`, so this proves the new image starts and answers in the cluster.
   6. **If it was paused** (replicas 0): scale back to 0. A shell `trap` does the same if any step fails, so a failed deploy never leaves a pod running. **If it was live**: wait for `https://api.avivops.com/healthz` → 200 (retries for up to ~2 min) and check that an unsigned `POST /webhooks/github` gets 401.

   So a deploy while paused costs ~2 minutes of pod time (≈ $0.0005) and ends paused, with the new image in the Deployment's template. A deploy while live has a short outage (`Recreate`, one replica: deliveries during it get a 502, D3) and ends live. *Alternatives:* deploys always resume (LB billing, $0.025/h, until you remember to pause); paused deploys that only update the template and start no pod (free, but nothing proves the image runs).

   **Consequence: the resume command changes.** After M8, the image tag in `30-deployment.yaml` is only the bootstrap tag. `kubectl apply -f deploy/k8s/` would roll the cluster **back** to it. Resume becomes `kubectl apply -f deploy/k8s/60-ingress.yaml` + `kubectl -n avivops scale deploy/avivops --replicas=1`, the mirror image of the pause. The README and the file's comment say so, and that manual changes go through `deploy/deploy.sh`.
4. **Deploy only when the image or the manifests can change.** Paths filter on `src/**`, `pyproject.toml`, `uv.lock`, `Dockerfile`, `.dockerignore`, `deploy/**` and `.github/workflows/{ci,deploy}.yml`. A docs-only merge doesn't restart a live pod for nothing. `workflow_dispatch` deploys `main`'s head on demand.
5. **Image tag:** `git rev-parse --short=12 HEAD` (`${GITHUB_SHA::12}`), as in the README and the policy test. Built natively on the `ubuntu-24.04` runner (amd64), pushed to `us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:<sha12>`. Tags aren't reused.
6. **Container smoke test as a script** (`deploy/smoke-test.sh <image>`), automating M5.4's checks: run with `--read-only --cap-drop ALL --security-opt no-new-privileges`, a throwaway RSA key generated into a temp dir and dummy settings, then check UID 10001, `/healthz` → 200, unsigned webhook → 401, and that `docker stop` exits cleanly. No GitHub or Anthropic call. It runs in `ci.yml`'s `image` job, so it gates both PRs and deploys. I run it locally on the Mac first (free).
7. **Concurrency:** `deploy.yml` uses `concurrency: { group: deploy-production, cancel-in-progress: false }`. A running deploy is never cancelled. GitHub keeps only the newest waiting run, which is fine since it deploys the latest `main`. Rule for us: don't pause or resume by hand while a deploy runs (the script reads the state once, at its start).
8. **WIF, restricted by IDs, `main` and the workflow** (M8.4, yours):
   - Pool `github`, OIDC provider `github-actions` (issuer `https://token.actions.githubusercontent.com`). Mapping: `google.subject=assertion.sub`, plus `attribute.repository_id`, `attribute.ref`, `attribute.workflow_ref`, `attribute.environment`.
   - Condition: `assertion.repository_id == '1451926991' && assertion.ref == 'refs/heads/main' && assertion.workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/deploy.yml@') && assertion.environment == 'production'`. The **numeric** repository ID survives renames and can't be taken over by a re-created repository of the same name, and only the deploy job on `main` can get in. PRs, forks, other branches and `ci.yml` can't.
   - Service account `github-deployer`: `roles/artifactregistry.writer` on the repository `avivops` only, `roles/container.developer` on the project, and `roles/iam.workloadIdentityUser` on itself for `principalSet://…/attribute.repository_id/1451926991`. No key is ever created.
   - *Narrower option, not taken:* `container.clusterViewer` + a Kubernetes Role in the `avivops` namespace. It's more objects, and the Namespace and custom resources are cluster-scoped. Possible in M10's hardening.
9. **Environment `production` (A3), no required reviewer.** Deployment branch policy: `main` only. The WIF condition checks it as well. A required reviewer would make you approve every merge's deploy a second time. You're the only author, and deploys keep the paused state, so I'd skip it. Easy to add later (one setting).
10. **Non-secret settings are committed in `deploy.yml`'s `env:`** (project, region, cluster, image path, WIF provider, SA email, URL), as with the manifests (M6 decision 6). *Instead of* repository variables (A1): those values aren't secret, and in the workflow file they're reviewed in PRs and versioned. A1 is then marked "replaced".
11. **Supply chain:** every action pinned to a full commit SHA (with the version in a comment). Top-level `permissions: {}`, each job asks for only what it needs. `actions/checkout` with `persist-credentials: false`. No `pull_request_target`. Base images pinned **by digest** (`python:3.12-slim-trixie@sha256:…`, `ghcr.io/astral-sh/uv:0.13.6@sha256:…`, multi-arch index digests so arm64 builds on the Mac still work). `.github/dependabot.yml`: weekly update PRs for `docker` and `github-actions` only (Python dependencies stay manual: they change the engine). Dependabot PRs run CI like any PR.
12. **Artifact Registry cleanup policy** (M8.4, yours): keep the 10 most recent versions, delete the others once they're older than 30 days. Images are ~75 MB, so this stays inside the 0.5 GB free tier. The running tag is always among the newest. Rollback (M10 runbook) uses those 10.
13. **Branch protection (G9 / roadmap M8.4):** a ruleset on `main` requiring the `lint-test` and `image` checks, and blocking force pushes and deletion. No required review (you merge your own PRs). Created after the checks have run once, so their names can be picked.
14. **Verification needs a merge.** The WIF condition only admits `deploy.yml` on `main`, so the first real deploy is the merge of this milestone's PR. Before the merge, I verify everything else: CI on the PR itself (a `pull_request` run uses the PR's own `ci.yml`), the test gate (a throwaway PR with a failing test), the smoke test, `deploy.sh --dry-run` (server dry run with your credentials), and **one real `deploy.sh` run from your laptop in paused mode with the existing tag** (about 2 minutes of pod time). After the merge: the merge's own deploy run (paused path), then one **live** deploy (you resume, I trigger `workflow_dispatch`, then I check HTTPS and you pause again: ~20 minutes of LB and pod time, ≈ $0.02). The results go in a **small follow-up docs PR** (`avivops/m8-results`, docs only, so it triggers no deploy). That means M8 is one feature PR plus one docs-only results PR.

## Subtasks (in order)

| # | Who | Subtask | Files / output | Depends on |
|---|---|---|---|---|
| **M8.0** | me | Commit this plan. | `12-m8-plan.md` | your approval |
| **M8.1** | me | **Ruff rule set** (decision 1): `[tool.ruff]` in `pyproject.toml`, fix or `noqa` the 13 findings, `uv run ruff check .` clean. | `pyproject.toml`, `src/agent_workflow/{nodes,observability,risk_agent,router,tools,llm,cli}.py`, `tests/test_pipeline.py` | M8.0 |
| **M8.2** | me | **`ci.yml` + smoke test** (decisions 2, 6, 11): the workflow, `deploy/smoke-test.sh`, run locally against an amd64 build; `actionlint` (if available via `uvx`/`brew`; otherwise noted). pytest from a clean clone. CI then runs for real on the M8 PR. | `.github/workflows/ci.yml`, `deploy/smoke-test.sh` | M8.1 |
| **M8.3** | me | **Digest pinning + Dependabot** (decision 11): Dockerfile digests (read with `docker buildx imagetools inspect`, free), `.github/dependabot.yml`; local arm64 and amd64 builds. | `Dockerfile`, `.github/dependabot.yml` | M8.2 |
| **M8.4** | you, guided | **GCP + GitHub setup** (decisions 8, 9, 12): WIF pool + provider, service account and its three bindings, AR cleanup policy (dry run first), environment `production` with its branch policy. All free. I check with `gcloud … describe` and `gh api`. Before this: please read this month's spend in *Billing → Reports* and tell me the number. | notes here; checklist C9, A1, A3 | M8.0 |
| **M8.5** | me | **`deploy/deploy.sh` + `deploy.yml`** (decisions 3, 4, 5, 7, 10): the script with a `--dry-run` mode (server dry run), the workflow, the 30-deployment comment, the policy test that the deploy file still holds a SHA tag. `deploy.sh --dry-run` against the cluster (free). | `deploy/deploy.sh`, `.github/workflows/deploy.yml`, `deploy/k8s/30-deployment.yaml` (comment), tests | M8.2, M8.4 |
| **M8.6** | you run, I verify | **Pre-merge checks** (decision 14): one real `deploy.sh` run from your laptop, paused path, existing tag (you run it; ≈ $0.0005). The failing-test gate on a throwaway PR (I open and close it with `gh`, branch deleted). | results here | M8.5 |
| **M8.7** | me | **Docs + PR:** phase README, roadmap M8 (as built), architecture D10 (as built) and §7 (CI → GCP row), checklist C9, A1, A3, G9, `deploy/k8s/README.md` (deploy by merge, the new resume command, rollback pointer), limitations carried forward. PR-readiness check, push, one PR. | docs | M8.6 |
| **M8.8** | you merge; then you + me | **After the merge:** watch the merge's deploy run; the ruleset on `main` (decision 13); one live deploy (you resume and pause; ≈ $0.02). Results in the follow-up docs PR. | `avivops/m8-results` PR | your merge |

After each **code** subtask: `uv run pytest`, `uv run ruff check .` (from M8.1 on, the whole repository), one commit, a short report, then I wait for your "continue". **External** subtasks get one commit each that records their non-secret results in this file.

## Acceptance criteria
- `uv run ruff check .` is clean with the pinned rule set; `uv run pytest` passes (697 + new tests).
- The M8 PR shows green `lint-test` and `image` checks; a PR with a failing test shows a red check (and, once the ruleset exists, can't be merged).
- A merge to `main` that touches `src/` produces a `deploy.yml` run that pushes `…/avivops:<sha12>`, and the Deployment's template then names that tag. Paused before → paused after (`replicas: 0`, no Ingress, `gcloud compute forwarding-rules list` empty). Live before → live after, `https://api.avivops.com/healthz` 200 on the new image.
- A docs-only merge triggers no deploy.
- No Google key exists: `gcloud iam service-accounts keys list` for the deploy SA shows only Google-managed keys, and the repository has no Actions secrets for GCP. A `workflow_dispatch` of `deploy.yml` on another branch fails at authentication (also checked by reading the provider's condition).
- No Anthropic call anywhere in CI.

## Cost
Prices from Google's and GitHub's pricing pages as I know them; I re-check the Artifact Registry page in M8.4 and record the result here.

| Item | Cost |
|---|---|
| GitHub Actions (public repository, standard runners) | free |
| WIF, STS, IAM, service account | free |
| Artifact Registry storage: 0.5 GB/month free, then ≈ $0.10/GB-month; ~75 MB per image, ≤ 10 kept (decision 12) | ≈ $0 – $0.03/month |
| Pushes into Artifact Registry, pulls from the same region | free |
| A deploy while paused: ~2 min of pod time | ≈ $0.0005 each |
| A deploy while live: no extra (the LB and pod are already billing) | — |
| M8.6 laptop deploy + M8.8 live deploy (~20 min LB + pod) | ≈ $0.02 |
| Anthropic | $0 (no LLM in CI or in the smoke test) |

**M8 adds well under $0.10 this month** and a few cents a month afterwards. The month's total is still dominated by M7's reserved IP (≈ $7.3/month) and December's one-time ₪39 domain, which M7 estimated at ₪60–65 against the ₪70 budget. I can't read the billing data (the Budget API isn't enabled and I won't enable it), so M8.4 starts with you reading the current spend. Nothing in M8 is close to moving it.

## Risks
- **`kubectl apply` by hand rolls the image back** (decision 3). Mitigation: the README, the manifest comment and the new resume command. M10 can add a guard.
- **A pause or resume during a deploy** can leave a mixed state, e.g. resumed by hand while the script scales back to 0. Mitigation: concurrency group + documented rule; the README's "Is it running?" commands show the state.
- **The WIF condition is wrong**, so auth fails. Visible right away in the merge's run. Fix the provider with `gcloud … providers update-oidc`; no code change.
- **Recreate outage during a live deploy:** deliveries in that window get a 502 and aren't retried by GitHub (known, D3). Redeliver or push again.
- **Runner kubectl/gcloud versions drift.** The runner image updates them; `get-gke-credentials` only writes a kubeconfig. If a version breaks `kubectl set image --local`, the run fails before touching the cluster.
- **Dependabot digest PRs** change the base image. They go through the same smoke test; you review and merge them (a merge deploys).

## Out of scope
E2E against a real PR and the test-repo token (M9); alerts, runbook, rollback rehearsal, SSL policy, resource tuning, a narrower deploy role (M10); `ruff format`; Python dependency updates via Dependabot; staging, Terraform, progressive delivery (Phase 2, D10).

---

## Implementation notes

### M8.1: ruff rule set (2026-12-14)
`[tool.ruff]` in `pyproject.toml`: `select = ["E4", "E7", "E9", "F", "I", "UP", "B", "SIM"]`, `target-version = "py312"`, as in decision 1. Two settings were added that the plan didn't name:
- `line-length = 120`. It only sets where the import sorter wraps (E501 stays off). At ruff's default of 88, 5 of the 7 import findings were re-wrapping existing one-line imports. The code has no single width (168 lines over 110 characters, 41 over 120), and 120 keeps today's imports as they are.
- `src = ["src"]`. With ruff's default roots (`.` and `src`), the local `langfuse/` compose folder made the `langfuse` package look first-party, and the sorter moved a `langfuse` import in `observability.py` into the wrong order.

With those two settings the rule set found **8**, not 13: 2 import-sorting fixes (a stray blank line in `observability.py`, one misplaced import in `tests/test_pipeline.py`); 3 UP047 (`llm.py`'s generic functions now use PEP 695 syntax, `def f[SchemaT: BaseModel](…)`, and the module-level `TypeVar` is gone; the bound was checked at runtime); 2 B905; 1 SIM115 (`cli.py`, `# noqa` with the reason). **One B905 deviates from the plan:** in `test_tool_output_bounds`, `strict=True` failed. The header list is capped at `TOOL_MAX_HUNK_HEADERS` while `search_diff` returns every hunk, so the test pairs only the first ones. That `zip` is `strict=False` with a comment; the other (`test_jev_routing`, lengths asserted just before) is `strict=True`. `uv run ruff check .` clean; 697 passed (with an empty environment).

### M8.2: `ci.yml` and the container smoke test (2026-12-14)
- **`.github/workflows/ci.yml`**, as decision 2: triggers `pull_request` (to `main`), `workflow_dispatch`, `workflow_call`; `permissions: {}` at the top, `contents: read` per job; a PR's older run is cancelled by a newer push. Job `lint-test`: `uv sync --frozen`, `uv run ruff check .`, `uv run pytest -q`. Job `image`: `docker build --platform linux/amd64`, then the smoke test. Actions pinned by SHA, read with `gh api` today: `actions/checkout` **v7.0.1** (`3d3c42e…`), `astral-sh/setup-uv` **v10.4.2** (`36300ba…`), with uv 0.13.6 as in the Dockerfile and its cache on. Their inputs (`persist-credentials`, `version`, `enable-cache`) were checked in each action's `action.yml` at that tag.
- **`deploy/smoke-test.sh <image>`**: runs the image with `--read-only --cap-drop ALL --security-opt no-new-privileges`, and the three secrets as **read-only files at the GKE paths** (`*_FILE` variables and the key path), so it exercises the production startup path rather than plain variables. The values are throwaway: a fresh 2048-bit RSA key and random strings in a temp dir (mode 644, so UID 10001 can read them through the bind mount on Linux). Checks: image user `10001:10001` and process UID 10001; `/healthz` → `{"status":"ok"}`; unsigned webhook → 401; a write to `/app` fails; `docker stop` → `worker queue stopped` logged (exit 0); neither throwaway secret appears in the logs. A trap removes the container and the temp dir. No GitHub or Anthropic call.
- **Results (local, free):** arm64 build passed in ~4 s; amd64 build (75.5 MB, under emulation) passed in ~5.5 s. Run against a wrong image (`python:3.12-slim-trixie`), it fails with exit 1 and "the container exited at once". No containers left behind.
- **`tests/avivops/test_workflows.py`** (11 offline tests): no default permissions and every job states its own; no `pull_request_target`; every action pinned to a 40-hex SHA with a `# vX.Y.Z` comment; checkout with `persist-credentials: false`; CI's triggers; no `secrets.`/`vars.`/`id-token`, no cloud or paid-API words in `ci.yml`; ruff on `.` and pytest; setup-uv's version equals the Dockerfile's uv; amd64 build followed by the smoke test on the same tag; the script is executable, strict and hardened. Mutation checks: unpinning setup-uv and turning `persist-credentials` on each made the matching test fail.
- **Clean clone** (no `.env`, empty environment): `uv sync --frozen`, `ruff check .` clean, **708 passed**.
- **Not run:** `actionlint` (not installed; I didn't download it). GitHub validates the workflow on the PR's first run, which is the real check for M8.2 and happens when the PR is opened (M8.7).

### M8.3: digest pinning and Dependabot (2026-12-14)
- **Digests** (multi-arch index digests, read with `docker buildx imagetools inspect`): `python:3.12-slim-trixie@sha256:5b5fe805…015016` (index with amd64 and arm64/v8 among 8 platforms) and `ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f…9986d0` (amd64, arm64).
- **Dockerfile change beyond the plan:** the `ARG PYTHON_IMAGE` is gone. Each image is now named once on a literal `FROM … AS python-base` / `AS uv` line, and `builder` and `runtime` build `FROM python-base`. Reason: GitHub's Dependabot docs (read today) don't say whether `FROM ${ARG}` references are updated, and a literal `FROM` line is the form its Docker updater reads. Nothing else used the build argument.
- **`.github/dependabot.yml`:** weekly, `docker` (directory `/`) and `github-actions` (one grouped PR). Python base: digest and patch updates only (minor/major ignored, so 3.12 stays until changed on purpose). Python dependencies aren't included. A uv image bump must also change setup-uv's `version` in `ci.yml`; `test_ci_uses_the_dockerfiles_uv_version` fails until it does.
- **Tests** (3 more in `test_workflows.py`): every external `FROM` pinned by tag and digest, no `$` in `FROM` lines, Dependabot's scope and the Python ignore rule.
- **Results (local, free):** `--no-cache` arm64 build and amd64 build both pass the smoke test; amd64 size unchanged (75,506,415 bytes), consistent with the digest being what the tag already pointed to. **711 passed**, `ruff check .` clean.
- **Not verified yet:** that Dependabot parses the file and opens PRs. That shows on GitHub after the merge (Dependabot reads the default branch).

### M8.4: GCP and GitHub setup (you, 2026-12-14/15)
Spend before starting: **₪40.02 of ₪70** this month (read by you in *Billing → Reports*). Everything below is free. All values are non-secret identifiers.
- **WIF pool** `projects/936912439652/locations/global/workloadIdentityPools/github` (`ACTIVE`). **Provider** `…/github/providers/github-actions` (`ACTIVE`, display name `AvivOps GitHub deploy`, shortened because of the 32-character limit), issuer `https://token.actions.githubusercontent.com`. Mapping: `google.subject=assertion.sub` plus `attribute.repository_id`, `attribute.ref`, `attribute.workflow_ref`, `attribute.environment`. Condition, read back as entered: `assertion.repository_id == '1451926991' && assertion.ref == 'refs/heads/main' && assertion.workflow_ref.startsWith('avivamidor1/intelligent-pr-review-assistant/.github/workflows/deploy.yml@') && assertion.environment == 'production'`.
- **Service account** `github-deployer@aviv-517610.iam.gserviceaccount.com` (enabled). Bindings, read back: `roles/artifactregistry.writer` on the repository `avivops` only; `roles/container.developer` on the project (no condition; it needed a re-run after an IAM propagation delay); `roles/iam.workloadIdentityUser` on the account for `principalSet://iam.googleapis.com/projects/936912439652/locations/global/workloadIdentityPools/github/attribute.repository_id/1451926991`. **Keys:** one `SYSTEM_MANAGED` only; no user-managed key exists.
- **Artifact Registry cleanup policy** from `deploy/artifact-registry-cleanup.json` (committed): delete versions older than 30 days (`tagState: any`) and keep the 10 most recent (Keep wins). **Deviation:** applied with `--no-dry-run`, without the planned dry run. Dry-run results appear only in Data Access audit logs, which would have to be turned on (`DATA_WRITE`, possible ingestion cost), and only after about a day. With one 75.5 MB image in the repository, nothing could match for weeks anyway. Read back: both rules, no dry-run flag.
- **Pricing re-checked** (Google's Artifact Registry pricing page, 2026-12-14): storage free up to 0.5 GiB-month **per billing account** (shared across projects), then $0.000136986/GiB-hour ≈ $0.10/GiB-month; same-location transfer free; pushes (ingress) free. Ten ~75 MB images ≈ 0.75 GB ≈ $0.03/month at most. The cleanup page lists no charge for policies; they take effect within about a day.
- **GitHub environment** `production`: deployment branch policy *selected branches*, one rule `main` (type `branch`); no required reviewers, no wait timer; 0 environment secrets, 0 variables. The repository still has 0 Actions secrets.

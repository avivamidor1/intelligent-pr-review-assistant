# AvivOps — Phase 1 documentation

> Step A (initial assessment) · 2026-12-13 · **Status: architecture D1–D13 and roadmap M0–M10 approved 2026-12-13** (with the amendments recorded below). **Phase 1 complete: M0–M10 done 2026-12-15.**
> This folder is new and separate from the engine's own docs (`docs/PLAN.md`, `docs/phases.md`), which were not modified.
> **Phase 2** (GitOps-style deployment with Terraform, Helm and GitHub Actions): [`../phase-2/`](../phase-2/README.md).
> `deploy/deploy.sh` and `deploy/k8s/`, named throughout these documents, were replaced by the [Helm chart](../../../deploy/helm/avivops/README.md) in M16; they are in the Git history.

| Document | Content |
|---|---|
| [01-assessment.md](01-assessment.md) | How the project works today, and the gap to Phase 1 |
| [02-architecture.md](02-architecture.md) | Proposed architecture, diagrams, decisions D1–D13, security, failure handling, future extensions |
| [03-roadmap.md](03-roadmap.md) | Milestones M0–M10 with tasks, dependencies, acceptance criteria and tests; progress tracker |
| [04-external-setup-checklist.md](04-external-setup-checklist.md) | Everything to do outside the repo (GitHub, GCP, DNS, secrets, CI), with doc links |
| [05-m1-plan.md](05-m1-plan.md) | Repository context vs. review quality (D6 options), and the M1 plan (Step B) |
| [06-m2-plan.md](06-m2-plan.md) | The M2 plan (Step B) and implementation notes: service skeleton & webhook receiver |
| [07-m3-plan.md](07-m3-plan.md) | The M3 plan (Step B): GitHub App auth, GitHub client, dry-run |
| [08-m4-plan.md](08-m4-plan.md) | The M4 plan (Step B), implementation notes and local E2E results: review pipeline |
| [09-m5-plan.md](09-m5-plan.md) | The M5 plan (Step B), container checks and the container E2E results: containerisation |
| [10-m6-plan.md](10-m6-plan.md) | The M6 plan (Step B), the deploy verification and the limitations carried forward: GCP foundation & first GKE deploy |
| [11-m7-plan.md](11-m7-plan.md) | The M7 plan (Step B), the public-endpoint verification, pause/resume with the load balancer, and the limitations carried forward: domain, Ingress & HTTPS |
| [12-m8-plan.md](12-m8-plan.md) | The M8 plan (Step B), implementation notes, the pre-merge checks and the limitations carried forward: CI/CD with GitHub Actions |
| [13-m9-plan.md](13-m9-plan.md) | The M9 plan (Step B), implementation notes, the pre-merge live run and the limitations carried forward: E2E tests |
| [14-m10-plan.md](14-m10-plan.md) | The M10 plan (Step B), the alert policies, the drills and the cleanup: operational readiness |
| [runbook.md](runbook.md) | **Operations:** alerts, status/resume/pause, deploy and rollback, logs, common failures, secret rotation, redelivery, certificate and token renewal |

---

## Summary

### What we have
- A high-quality, well-tested **review engine**: a 7-node LangGraph workflow on Claude Opus 5.5, with deterministic preprocessing and routing, one bounded ReAct agent, validation, calibrated confidence and explicit degradation. 158 offline tests (passing on `HEAD`).
- A CLI front-end: JSON file in → JSON review out (~40 s, ~$0.19 for the sample complex PR).
- Its input format is almost identical to what GitHub's PR-files API returns.

### What is missing
- Any GitHub integration (App, webhooks, auth, API client, comments).
- A network service, background execution, idempotency, structured logs.
- Per-repository context (today's context file describes Flask and is hard-wired).
- Container, GKE infrastructure, public HTTPS endpoint, CI/CD, E2E tests.
- ~~⚠️ The local working tree was broken by an uncommitted change to `src/agent_workflow/config.py`.~~ Resolved in M0.1: change discarded, 158 tests pass.

### What needs to be done externally (details in 04)
- **GitHub:** test repository, GitHub App (Pull requests R/W, Contents R, Metadata R; `pull_request` events; installable only on your account), private key, webhook secret, install on the test repo; later a test-repo token for E2E.
- **Google Cloud:** gcloud CLI, budget alert, APIs, Artifact Registry, GKE Autopilot cluster, Secret Manager + add-on, static IP, Workload Identity Federation for CI.
- **Domain/DNS:** pick a hostname, find your DNS host, A record → static IP, check CAA.
- **Anthropic:** separate production API key with a spend limit.

### Proposed architecture (details in 02)
One container on GKE Autopilot running a **FastAPI service around the existing engine**:
GitHub webhook → HTTPS Ingress (managed cert) → signature check + filter → `202` → bounded in-process queue → worker fetches PR via App installation token → adapter → **unchanged LangGraph engine** → Markdown renderer → one PR comment, updated in place on each push → JSON logs to Cloud Logging.
**No database, no broker, no extra services in Phase 1**; GitHub itself is the source of truth for installations and posted reviews. Durable queue, database, multiple replicas and a public App are explicitly deferred, behind seams that make them cheap to add.

### Recommended implementation order
M0 baseline & decisions → M1 engine seam & adapters (offline) → M2 webhook service → M3 GitHub App & client → M4 full loop on your laptop via smee.io → M5 Docker → M6 GKE deploy → M7 domain & HTTPS → M8 CI/CD → M9 E2E → M10 operations.
Principle: prove each layer **locally and offline first**, add the cloud only when the product loop already works.

---

## Assumptions (stated, not blocking)
1. Phase 1 has **one environment** (production) plus a test repository; no staging cluster.
2. ~~The GitHub App is private to your account.~~ **Amended 2026-12-13:** you and your partner must both be able to install it, so the App is installable by any account (**public**), and an **installation allowlist** (deny by default, by GitHub account ID) decides who gets paid reviews. See D2 and M2.3.
3. **Draft PRs are skipped**; they are reviewed when marked "Ready for review".
4. **Jev is off** in production; Langfuse is not used in the cloud.
5. Reviews appear as **one PR comment updated on each push** (not a new comment per push, not inline comments).
6. A pod restart may lose queued reviews; the next push re-triggers (documented limitation).

## Open questions
Only the first two block anything; the rest have a default.

| # | Question | Blocks | Default if you don't decide |
|---|---|---|---|
| Q1 | ~~The uncommitted `config.py` change: discard it?~~ **Resolved 2026-12-13: discarded; 158 tests pass.** | M0.1 | — |
| Q2 | ~~Hostname and DNS host?~~ **Decided:** `api.avivops.com` (domain registered via Google Cloud Domains). DNS host **confirmed 2026-12-14: Cloud DNS**, zone `avivops-com` in `aviv-517610`. | M7 | — |
| Q3 | ~~GCP region?~~ **Decided:** `us-central1` (low cost; latency doesn't matter for async webhooks). | M6 | — |
| Q4 | ~~Accept assumptions 1–6?~~ **Approved**, with assumption 2 amended (partner + allowlist). | M2–M4 | — |
| Q5 | ~~Repository-context strategy (D6)~~ **Decided: Option B.** M1.6 (paid comparison) **skipped**; M1 stays fully offline. | M1 | — |

## Current status (2026-12-15): Phase 1 complete
- ✅ **M0 done:** baseline restored (158 tests pass), `.DS_Store` ignored, PLAN.md §16 addendum, `ruff` in the dev group.
- ✅ **M1 done** ([05-m1-plan.md](05-m1-plan.md)): the project context is a per-review input (M1.1), a generic default context (M1.2), the repository-context builder (M1.3), the GitHub PR adapter (M1.4) and the PR comment renderer (M1.5), all offline and tested. M1.6 skipped.
- ✅ **M2 done** ([06-m2-plan.md](06-m2-plan.md)): FastAPI service (`uv run uvicorn avivops.app:app`) with validated env settings and JSON logs (M2.1), webhook size/signature/header checks (M2.2), event filter and the deny-by-default account allowlist on `repository.owner.id` (M2.3), delivery dedupe and the `JobQueue` seam with a recording stub (M2.4). New runtime dependencies: `fastapi`, `uvicorn`; dev: `httpx2`. 351 offline tests pass.
- ✅ **M3 done** ([07-m3-plan.md](07-m3-plan.md)): GitHub App settings and auth (client-ID JWT, installation tokens scoped to one repository, cached; M3.2), the shared GitHub transport with retries, rate limits and typed errors (M3.3a), the endpoints the review job needs (M3.3b) and a dry-run command, run successfully against the test repository (M3.4). New runtime dependency: `PyJWT[crypto]`. 537 offline tests pass. External items G1, G2, G4–G7 done.
- ✅ **M4 done** ([08-m4-plan.md](08-m4-plan.md)): the worker queue (bounded, per-PR coalescing, one job per PR, superseded flag, graceful drain; M4.1), the review job (GitHub → adapter → engine → renderer → one PR comment, updated in place; failures mapped per §8; M4.2), the service wiring (App settings and Anthropic key loaded at startup, fail fast) with integration tests (M4.3), and a local end-to-end run through smee.io on `avivamidor1/avivops-sandbox` PR #2 (M4.4). No new dependencies. 626 offline tests pass. External items G3 and G11 done; GitHub confirmed to fill `performed_via_github_app.client_id` on our comments.
- ✅ **M5 done** ([09-m5-plan.md](09-m5-plan.md)): the `python -m avivops` entrypoint reading `PORT` (default 8080; M5.1), an allowlist `.dockerignore` (M5.2), a two-stage `Dockerfile` with uv (`uv sync --frozen --no-dev --no-editable`, `python:3.12-slim-trixie`, non-root UID 10001, only the venv in the runtime; M5.3), offline container checks and a secrets audit (read-only FS without tmpfs, graceful SIGTERM drain, no secrets in history/config/filesystem, 375 MB arm64 / 353 MB amd64, amd64 build verified; M5.4), and the M4 smoke test repeated against the container through smee on `avivamidor1/avivops-sandbox` PR #3 (M5.5). No new dependencies. 645 offline tests pass.
- ✅ **M6 done** ([10-m6-plan.md](10-m6-plan.md)): secrets read from files (`*_FILE`, M6.1) and Uvicorn logs as JSON (M6.2); GCP foundation, Artifact Registry, the Autopilot cluster `avivops` in `us-central1` with the Secret Manager add-on, three secrets with per-secret IAM for the pod's KSA (M6.3, M6.5–M6.7, done by you); `deploy/k8s/` manifests with offline policy tests (M6.4); deployed and verified through `kubectl port-forward` and Cloud Logging, including a restart drain and one live review from the cluster on sandbox PR #4 (M6.8). New dev dependency: `pyyaml` (already locked). 690 offline tests pass. External items C1–C7 done.
- ✅ **M7 done** ([11-m7-plan.md](11-m7-plan.md)): global static IP `avivops-ip` (`34.117.122.90`) and the A record `api.avivops.com` in Cloud DNS (M7.1–M7.2, done by you); a BackendConfig health check on `/healthz`, a `ManagedCertificate`, a FrontendConfig 308 redirect, a GKE Ingress for that one host, and `FORWARDED_ALLOW_IPS` for the Google Front Ends (M7.3); live and verified with a Google Trust Services certificate, including a pause/resume cycle that deletes only the Ingress (M7.4); the GitHub App webhook moved from smee to `https://api.avivops.com/webhooks/github`, with one live review on sandbox PR #5 (M7.5). No code or dependency changes. 697 offline tests pass. External items C8, D2, D4, D5, G4b and G10 done.
- ✅ **M8 done** ([12-m8-plan.md](12-m8-plan.md)): a pinned ruff rule set over the whole repository (M8.1); `ci.yml` (ruff, offline tests, linux/amd64 image build + container smoke test) on every PR (M8.2); base images pinned by digest with Dependabot updates (M8.3); Workload Identity Federation (repository ID + `main` + `deploy.yml` + environment `production`), the `github-deployer` service account, an Artifact Registry cleanup policy and the `production` environment, all free (M8.4, done by you); `deploy/deploy.sh` (keeps the paused or live state) and `deploy.yml` (on merge: CI → build → smoke test → push `:<sha12>` → deploy) (M8.5); a real paused-path deploy from your laptop and the CI gate on a throwaway PR (M8.6). No new dependencies. 741 offline tests pass. External items C9, A3 done, A1 replaced. After the merge (M8.8): the merge's own deploy run passed end to end (WIF, push `:6c7380859dd3`, paused before → paused after), Dependabot ran, and the `main` ruleset requires `lint-test` and `image` with no bypass (G9). **Deferred:** the live-path deploy test, to the certificate-renewal window or a demo (from about 2026-12-29).
- **Workload paused by default** (cost control): the Ingress is deleted and the pod is at 0 when you're not testing. **Resume changed in M8:** `kubectl apply -f deploy/k8s/60-ingress.yaml` + `kubectl -n avivops scale deploy/avivops --replicas=1` (since M9: `deploy/workload.sh resume`); never `kubectl apply -f deploy/k8s/` by hand any more (it rolls the image back). See `deploy/k8s/README.md`.
- **Deploys happen by merging to `main`**; the cluster now runs images tagged with the merge commit (currently `6c7380859dd3`, paused).
- ✅ **M9 done** ([13-m9-plan.md](13-m9-plan.md)): **the first full CI run passed on 2026-12-15** (deploy `5aa1878` → automatic E2E on sandbox PR #7, both reviews `full` in ~11 s, paused again with no LB left). Getting there: the first CI E2E run after the merge (M9.7) failed safely at the resume check (a 404 from the new load balancer's default backend) and `restore` paused again; **M9.7a** makes `workload.sh resume` wait for 3 stable rounds; **M9.7b** fixes a race in the smoke test that failed the next deploy, and moves the install and a free token check before the resume. Built: the E2E runner `tests/e2e/run_e2e.py` (paid, not collected by pytest; its logic tested offline) (M9.1); `deploy/workload.sh status|resume|pause` (M9.2); a fine-grained token for `avivops-sandbox` only as the `production` environment secret, **expiring 2027-03-15**, and the WIF condition widened to `e2e.yml` (M9.3, you); `e2e.yml` after every successful deploy and on demand, never on PRs, keeping the paused or live state with an `always()` restore job (M9.4); a live run from the laptop on sandbox PR #6, both reviews `full` in ~11 s (M9.5); after the merge, the resume check (M9.7a), the smoke-test race and free checks before the resume (M9.7b). No new dependencies. 830 offline tests pass. All M9 live runs together cost ≈ $0.05. External items G8 and A2 done.
- **Resume and pause are now `deploy/workload.sh resume` / `pause`** (the same commands as before, in a tested script). **Every deploy is followed by an E2E run** (≈ $0.03, ~10 min of LB if paused), which ends in the state it found.
- ✅ **M10 done** ([14-m10-plan.md](14-m10-plan.md)): repository cleanup (local leftovers and the 13 merged milestone branches; every tracked file kept; M10.1); three Cloud Monitoring alert policies as files in `deploy/monitoring/` with offline tests (M10.2): `avivops-error-logged` (log-match on ERROR), `avivops-container-restarts`, `avivops-left-running` (pod up > 3 h, i.e. the LB left up); an email channel and the policies created by you, the ₪70 budget's alerts checked (M10.3); a fire drill (email received; a new log-based policy needed some minutes before it evaluated entries) and a rollback rehearsal on the paused path (M10.4); the [runbook](runbook.md) (M10.5); the main README rewritten around the current architecture with a Mermaid diagram (M10.6). **Skipped by you:** the Anthropic spend limit (for now) and the Phase 2 backlog file. Alerting is free (Google's charges start no earlier than 2027-09-01). 843 offline tests pass.
- **Phase 1 is complete.** Open dates, all in the [runbook](runbook.md#dates): **from about 2027-01-13** (*corrected in M17, was 2026-12-29*), resume for the certificate renewal (expiry 2027-01-28) and run the deferred live-path deploy and a live rollback then; **before 2027-03-15**, renew the E2E token (checklist G8). Possible later work: [02-architecture.md §9](02-architecture.md#9-phase-1-vs-future-extensions).

## Git and session workflow (from M2 on, decided 2026-12-14)
- **One branch per milestone**, cut from an up-to-date `main` (e.g. `avivops/m2-webhook-service`).
- **One commit per subtask** (M2.1, M2.2, …), each with all tests passing.
- **One PR per milestone**, opened when the milestone is done and its docs are updated. You merge it and pull `main` locally; Claude never merges.
- **One session per milestone:** each milestone starts in a new Claude session. The previous session ends with a short prompt to paste into it.
- The Step B (milestone plan) and Step C (subtask) approvals still apply inside each milestone.
- M0–M1 shipped together on `avivops/phase-1`, before this rule.

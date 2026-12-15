# 03 — Implementation Roadmap (AvivOps Phase 1)

> To avoid confusion with "Phase 1" (the product phase) and the old engine phases in `docs/phases.md`, the work units here are called **milestones M0–M10**, and their subtasks `M<n>.<k>`.
>
> Status legend: ⬜ not started · 🟨 in progress · ✅ done. Every milestone starts with Step B (plan + approval) and every subtask with Step C (explanation + approval), per the working method.

## Dependency overview

```mermaid
flowchart LR
    M0[M0 Baseline & decisions] --> M1[M1 Engine seam & adapters]
    M0 --> M2[M2 Service skeleton & webhook]
    X1{{External: GitHub App + test repo}} --> M3
    M1 --> M4
    M2 --> M3[M3 GitHub client]
    M3 --> M4[M4 Review pipeline, local E2E]
    M4 --> M5[M5 Container]
    X2{{External: GCP project, gcloud, billing}} --> M6
    M5 --> M6[M6 GCP foundation & first deploy]
    X3{{External: domain DNS}} --> M7
    M6 --> M7[M7 Public HTTPS endpoint]
    M7 --> M8[M8 CI/CD]
    M8 --> M9[M9 E2E tests in CI]
    M9 --> M10[M10 Operational readiness]
    M2 -.-> M8a[CI tests job can start early]
```

| # | Milestone | Status | Main external dependency |
|---|---|---|---|
| M0 | Baseline & decisions | ✅ | — |
| M1 | Engine seam & pure adapters | ✅ ([05-m1-plan.md](05-m1-plan.md)) | — |
| M2 | Service skeleton & webhook receiver | ✅ ([06-m2-plan.md](06-m2-plan.md)) | — |
| M3 | GitHub App & GitHub client | ✅ ([07-m3-plan.md](07-m3-plan.md)) | GitHub App, test repo |
| M4 | Review pipeline + local end-to-end | ✅ ([08-m4-plan.md](08-m4-plan.md)) | smee.io channel, Anthropic key |
| M5 | Containerisation | ✅ ([09-m5-plan.md](09-m5-plan.md)) | Docker (installed) |
| M6 | GCP foundation & first GKE deploy | ✅ ([10-m6-plan.md](10-m6-plan.md)) | gcloud, APIs, cluster, Artifact Registry, Secret Manager |
| M7 | Domain, Ingress & HTTPS | ✅ ([11-m7-plan.md](11-m7-plan.md)) | DNS record in Cloud DNS, static IP |
| M8 | CI/CD with GitHub Actions | ✅ ([12-m8-plan.md](12-m8-plan.md); live-path deploy test deferred) | Workload Identity Federation |
| M9 | E2E tests | ✅ ([13-m9-plan.md](13-m9-plan.md); first full CI run passed 2026-12-15) | Test-repo token as a `production` environment secret |
| M10 | Operational readiness | ✅ ([14-m10-plan.md](14-m10-plan.md); the Phase 2 backlog dropped) | Budget alert, alerting channel |

M1 and M2 are independent and can be done in either order. M5 (Dockerfile) technically only needs M2, but building it after M4 avoids re-doing it.

---

## M0 — Baseline & decisions

- **Objective:** start from a green, committed baseline and lock in the Phase 1 decisions.
- **Why:** the working tree currently fails to import (see 01-assessment §1.11). Building on it would mix an accidental change into every later diff.
- **Tasks:**
  - **M0.1** Inspect the uncommitted `config.py` change with you; most likely `git restore src/agent_workflow/config.py` (your call — it's your change). Add `.DS_Store` to `.gitignore`. Confirm `uv run pytest` = 158 passed.
    - ✅ 2026-12-13: `config.py` change discarded (approved); import OK; `uv run pytest` → 158 passed; `.DS_Store` added to `.gitignore`.
  - ✅ **M0.2** Docs approved 2026-12-13 (Q2 `api.avivops.com`, Q3 `us-central1`, Q4 approved with the partner/allowlist amendment).
  - ✅ **M0.3** PLAN.md §16 addendum added; `ruff` 0.17.7 added to the dev group (`requirements.txt` unaffected). `ruff check .` reports 23 findings with ruff's built-in defaults (the project has no ruff config yet). Choosing the rule set and fixing them is part of M8.1, so the code stays unchanged until then.
  - **M0.2** Review this documentation; resolve the open questions in [README.md](README.md#open-questions).
  - **M0.3** Add a short "AvivOps service" addendum to `docs/PLAN.md` (new scope; supersedes the "no GitHub / no server" constraints of §4/§11 for the service only) and a pointer to `docs/avivops/phase-1/`. Add `ruff` to the dev group and a `ruff check` command (optional, recommended for CI).
- **Deliverables:** clean `git status`, approved decisions, PLAN.md addendum.
- **Dependencies:** none.
- **External actions:** none.
- **Technologies:** git, uv, pytest.
- **Acceptance criteria:** `uv run pytest` passes on a clean tree; decisions D1–D13 approved or amended.
- **Testing:** existing suite.

## M1 — Engine seam & pure adapters (no network)

- **Objective:** make the engine callable with GitHub-shaped data and per-repo context, using pure, fully unit-tested functions.
- **Why:** this is the riskiest *logic* change (it touches the engine), and it can be proven offline before any infrastructure exists.
- **Tasks:**
  - ✅ **M1.1** *(done 2026-12-13)* Optional `project_context: str` in `GraphInput`/`ReviewState`; `parse_pr`, the architecture prompt and the risk agent read it from state; the CLI passes nothing, so the bundled file applies as before. PLAN.md §4/§6/§16 updated.
  - ✅ **M1.2** *(done 2026-12-14)* `default_project_context.md`: generic conventions, **no** core paths.
  - ✅ **M1.3** *(done 2026-12-14)* `avivops/context.py`: the D6 Option B context builder (`files_to_fetch`, `build_context` → markdown + provenance), offline tests.
  - ✅ **M1.4** *(done 2026-12-14)* `avivops/adapter.py`: GitHub PR JSON + list of file objects → `PRInput` dict (`filename→path`, `additions/deletions`, `patch→diff`, status mapping incl. `copied/changed`), with tests on recorded real API responses (added, removed, renamed, binary, too-large-no-patch).
  - ✅ **M1.5** *(done 2026-12-14)* `avivops/render.py`: `ReviewOutput` + degraded/fallback/head SHA → Markdown with hidden marker; mention neutralising; length cap; tests incl. snapshot of the sample review.
- **Deliverables:** engine accepts context; context builder, adapter + renderer with tests. (Numbering follows [05-m1-plan.md](05-m1-plan.md).)
- **Dependencies:** M0.
- **External actions:** none (fixtures can be captured with `gh api` from any public PR).
- **Technologies:** Python, Pydantic, LangGraph state.
- **Acceptance criteria:** CLI output unchanged on `pr_input.json` (offline graph tests still pass); adapter output validates as `PRInput`; renderer never emits a raw `@user` and never exceeds the cap.
- **Testing:** unit tests; existing 158 tests untouched and passing.

## M2 — Service skeleton & webhook receiver

- **Objective:** a running FastAPI service that verifies and filters GitHub webhooks and answers in milliseconds.
- **Why:** the entry point of the whole system; security-critical (signature verification).
- **Tasks:**
  - **M2.1** Add `fastapi`, `uvicorn` (explain each). `settings.py` with validated env settings (fail fast). `app.py` with `GET /healthz`. JSON logging.
  - **M2.2** `webhooks.py`: HMAC-SHA256 verification on the raw body (constant-time), header parsing, body-size limit.
  - **M2.3** Event filter: `pull_request` + actions `opened|synchronize|reopened|ready_for_review`, skip drafts/closed; log-only handling of `installation*` and `ping`; **account allowlist (required, deny by default)** on `repository.owner.id`.
  - **M2.4** Delivery-ID dedupe (bounded LRU) and a stub `JobQueue` that just records jobs.
- **Deliverables:** `uv run uvicorn avivops.app:app` serves `/healthz` and `/webhooks/github`.
- **Dependencies:** M0.
- **External actions:** none yet (tests use a test secret and recorded payloads).
- **Technologies:** FastAPI, Uvicorn, `hmac`, `logging`.
- **Acceptance criteria:** valid signed payload → 202 + job recorded; bad/missing signature → 401; ignored events → 2xx without job; duplicate delivery → not re-enqueued.
- **Testing:** FastAPI `TestClient` tests with recorded GitHub payloads, signed in the test.

## M3 — GitHub App & GitHub client

- **Objective:** AvivOps can authenticate as the App and as an installation, and call the endpoints it needs.
- **Why:** the "real GitHub integration".
- **Tasks:**
  - ✅ **M3.1** *(you, external; done 2026-12-14)* Create the GitHub App, test repository, install the App on it — see checklist §GitHub.
  - ✅ **M3.2** *(done 2026-12-14)* `github_auth.py`: RS256 App JWT (iat −60 s, exp ≤ 10 min), installation token exchange, in-memory cache with early refresh. Add `PyJWT[crypto]`. As built: the JWT issuer is the App's **client ID** (GitHub's recommendation), and tokens are scoped to the job's repository.
  - ✅ **M3.3** *(done 2026-12-14, as M3.3a request layer + M3.3b endpoints; the shared transport is `github_http.py`; a Git Trees call was added for D6)* `github_client.py`: get PR, list PR files (pagination via `Link`), get file content at ref (404 → None, size cap), list/create/update issue comments; retries with backoff for 5xx/429/secondary rate limits honouring `Retry-After`/`x-ratelimit-reset`; request timeouts; `User-Agent: AvivOps`.
  - ✅ **M3.4** *(done 2026-12-14; also takes `--repo-id`, and `--context`)* A local "dry-run" script: given installation ID + repo + PR number, fetch and print the adapted `PRInput` (no LLM, no comment). Ran successfully against the test repository.
- **Deliverables:** tested client; dry-run works against your test repo.
- **Dependencies:** M2 (settings, logging), external App.
- **External actions:** App creation, private key download, test repo — checklist G1–G7.
- **Technologies:** GitHub REST API, JWT/RS256, httpx.
- **Acceptance criteria:** unit tests with `httpx.MockTransport` cover token caching/refresh, pagination, retry/backoff, 404s; dry-run prints a valid `PRInput` for a real PR.
- **Testing:** offline unit tests; one manual run against GitHub (free, no LLM).

## M4 — Review pipeline + local end-to-end

- **Objective:** opening or updating a PR in the test repo produces an AvivOps comment, with the service running on your laptop.
- **Why:** proves the full product loop before any cloud work — cloud debugging is slower and costlier.
- **Tasks:**
  - ✅ **M4.1** *(done 2026-12-14)* `queue.py`: `WorkerQueue` — bounded waiting jobs, N worker threads, per-PR coalescing, one job per PR at a time, a superseded flag for the running job, graceful drain on shutdown (FastAPI lifespan). The job timeout is a cooperative deadline checked by the job (M4.2).
  - ✅ **M4.2** *(done 2026-12-14)* `review_job.py`: token → PR → stale/closed checks → our comment (App author + marker) → files → context (base commit) → adapter → `build_graph().invoke` → render → stale check → upsert comment; outcome mapping (full/degraded/fallback/fatal and the skips). Failure notices carry `state=failed`, so a failed commit is retried.
  - ✅ **M4.3** *(done 2026-12-14; also the service wiring: App settings and Anthropic key loaded at startup, fail fast)* Integration tests: fake GitHub (MockTransport) + fake engine through the real app; comment create vs update, stale-skip, fatal-notice, coalescing.
  - ✅ **M4.4** *(done 2026-12-14; results in [08-m4-plan.md](08-m4-plan.md))* Local E2E: smee.io forwarded the App's webhooks to `localhost`; opened, pushed to, double-pushed and reopened a PR in the test repo; an invalid Anthropic key produced the failure notice.
- **Deliverables:** working local service; recorded demo of a real comment.
- **Dependencies:** M1, M3.
- **External actions:** smee.io channel; temporarily set the App webhook URL to the smee URL; Anthropic key in local `.env`.
- **Technologies:** threading/`concurrent.futures`, FastAPI lifespan.
- **Acceptance criteria:** opened → one comment; push → same comment updated with new SHA; rapid double push → one review for the latest SHA; invalid Anthropic key → failure notice comment; all offline tests green.
- **Testing:** offline integration tests + manual local E2E (a few cents of LLM usage; uses a tiny PR).

## M5 — Containerisation

- **Objective:** a small, secure, reproducible image that runs the service.
- **Why:** GKE runs containers; also gives you identical local and cloud runtime.
- **Tasks:**
  - *As built (numbering follows [09-m5-plan.md](09-m5-plan.md), which split the original three tasks into five):*
  - ✅ **M5.1** *(done 2026-12-14)* `python -m avivops` (`src/avivops/__main__.py`): reads `PORT` (default 8080, 1–65535), binds `0.0.0.0`, runs `avivops.app:app` with Uvicorn; exec form, so SIGTERM reaches Uvicorn and the lifespan drains.
  - ✅ **M5.2** *(done 2026-12-14)* `.dockerignore` as an **allowlist** (`pyproject.toml`, `uv.lock`, `README.md`, `src/` only), with `.env*`, `*.pem`, `*.key`, `langfuse/`, `.venv`, `.git` and bytecode excluded explicitly; a test checks it.
  - ✅ **M5.3** *(done 2026-12-14)* Two-stage `Dockerfile`: `python:3.12-slim-trixie` + uv 0.13.6, `uv sync --frozen --no-dev --no-editable` (dependency layer cached separately); runtime holds only `/app/.venv` (root-owned), `USER 10001:10001`, `PORT=8080`, `CMD ["python", "-m", "avivops"]`. Base images pinned by tag (digests in M8).
  - ✅ **M5.4** *(done 2026-12-14)* Offline checks with a throwaway key: non-root, `--read-only` with no tmpfs, `--cap-drop ALL`, `no-new-privileges`; `/healthz` 200, unsigned webhook 401, SIGTERM drain, fail-fast exit 3; secrets audit of history, config and filesystem clean; 375 MB (arm64) / 353 MB (amd64); amd64 build verified.
  - ✅ **M5.5** *(done 2026-12-14)* The M4 smoke test against the container through smee (sandbox PR #3): opened → review, push → same comment updated, reopen → `already_reviewed`, stop → `dropped: 0`. Configuration passed by name (not `--env-file`, which would pass `JEV_API_KEY`); the key mounted read-only.
- **Deliverables:** image builds; container passes the local E2E.
- **Dependencies:** M4.
- **External actions:** none.
- **Technologies:** Docker, uv.
- **Acceptance criteria:** image runs as non-root, read-only FS; `/healthz` 200; no secrets inside the image (`docker history`/inspect checked); size noted.
- **Testing:** manual container smoke test; (later automated in M8).

## M6 — GCP foundation & first GKE deploy

- **Objective:** the service runs in GKE, reachable via `kubectl port-forward`.
- **Why:** separates "does it run in Kubernetes?" from "is it reachable from the internet?" — easier debugging.
- **Tasks:**
  - *As built (numbering follows [10-m6-plan.md](10-m6-plan.md); M6.0 was the plan):*
  - ✅ **M6.1** *(done 2026-12-14)* Secrets from files: optional `AVIVOPS_WEBHOOK_SECRET_FILE` and `ANTHROPIC_API_KEY_FILE` (one of `X`/`X_FILE`, never both; size-capped, whitespace stripped). The Anthropic key goes into the process's environment only.
  - ✅ **M6.2** *(done 2026-12-14)* Uvicorn's own logs as JSON on stdout through `JsonFormatter`; `GET /healthz` 2xx access lines dropped.
  - ✅ **M6.3** *(you, done 2026-12-14)* GCP foundation (C1–C3): auth plugin, region `us-central1`, APIs enabled, budget alert ₪70/month.
  - ✅ **M6.4** *(done 2026-12-14)* `deploy/k8s/` (Namespace, ServiceAccount, SecretProviderClass, Deployment, Service; numeric prefixes for apply order), its README (deploy, check, pause/resume, teardown) and 16 offline policy tests.
  - ✅ **M6.5** *(you, done 2026-12-14)* Artifact Registry repo `avivops` (C4); `linux/amd64` image `…/avivops/avivops:ef5a8ee13eb3`, 75.5 MB compressed.
  - ✅ **M6.6** *(you, done 2026-12-14)* Autopilot cluster `avivops` (C5), regional `us-central1`, Regular channel, GKE 1.36, Secret Manager add-on on. Server dry run accepted; Autopilot only added `ephemeral-storage: 1Gi`.
  - ✅ **M6.7** *(you, done 2026-12-14)* Three secrets in Secret Manager (C6; a new production Anthropic key), `secretAccessor` per secret for the `avivops/avivops` KSA principal (C7).
  - ✅ **M6.8** *(done 2026-12-14)* Applied and verified: 1/1 Ready, UID 10001, read-only FS, no SA token, no Kubernetes Secrets, no forbidden env vars; port-forward `/healthz` 200 and unsigned webhook 401; Cloud Logging all `jsonPayload` with correct severity; restart drains with `dropped: 0`. M6.8b: one live review from GKE through smee (sandbox PR #4), outcome `full` in 7.2 s.
  - ✅ **M6.9** *(done 2026-12-14)* Docs, limitations carried into M7, PR.
- **Deliverables:** pod Running/Ready; `kubectl port-forward` → `/healthz` 200; logs visible in Cloud Logging.
- **Dependencies:** M5, external GCP setup.
- **Technologies:** GKE Autopilot, Artifact Registry, Secret Manager, Workload Identity, kubectl.
- **Acceptance criteria:** pod starts with secrets from Secret Manager (no secrets in YAML/git); restart works; logs are JSON and parsed in Cloud Logging.
- **Testing:** manual verification steps documented in the milestone plan.

## M7 — Domain, Ingress & HTTPS

- **Objective:** `https://api.avivops.com/healthz` works publicly with a valid certificate, and GitHub delivers webhooks to it.
- **Why:** GitHub needs a public HTTPS URL.
- **Tasks:**
  - ✅ **M7.0** *(done 2026-12-14)* Plan approved, with pause/resume that deletes the Ingress (cost control; budget kept at ₪70).
  - ✅ **M7.1** *(you, done 2026-12-14)* Reserved the global static IP `avivops-ip` = `34.117.122.90`.
  - ✅ **M7.2** *(you, done 2026-12-14)* A record `api.avivops.com` → `34.117.122.90` (TTL 300) in the Cloud DNS zone `avivops-com`. No CAA records.
  - ✅ **M7.3** *(done 2026-12-14)* `35-backendconfig` (LB health check `/healthz` on 8080), `50-managedcertificate`, `51-frontendconfig` (308 redirect), `60-ingress` (`gce` class, one host), Service BackendConfig annotation, `FORWARDED_ALLOW_IPS` (Google Front End ranges + LB IP); 7 new policy tests; server dry run accepted. A local check showed Uvicorn stops listening before the drain, so `/healthz` fails during it (no app change).
  - ✅ **M7.4** *(done 2026-12-14)* Applied and verified: HTTPS 200 ~11 min after the first apply, valid Google Trust Services certificate, HTTP → 308, backend `HEALTHY`, bare IP → default backend, real client IPs logged. Pause (delete the Ingress, scale to 0) and resume (`kubectl apply`, ~5½ min) verified; the IP and certificate survive.
  - ✅ **M7.5** *(you, done 2026-12-14)* Webhook URL moved to `https://api.avivops.com/webhooks/github`; redelivery 200; sandbox PR #5 → 202 → review comment (outcome `full`) ~11 s after the PR opened.
  - ✅ **M7.6** *(done 2026-12-14)* Docs, limitations carried into M8+, PR.
- **Deliverables:** first cloud-hosted review comment.
- **Dependencies:** M6, DNS access.
- **Technologies:** GKE Ingress, Google Cloud Load Balancing, Google-managed certificates, DNS.
- **Acceptance criteria:** valid TLS (no warnings), webhook "Recent Deliveries" show 202, comment appears on the PR; HTTP redirects to HTTPS.
- **Testing:** `curl -v`, GitHub delivery log, real PR.

## M8 — CI/CD with GitHub Actions

- **Objective:** every PR is tested; every merge to `main` is built and deployed automatically.
- **Why:** repeatable, auditable deployments; no laptop-only knowledge.
- **Tasks:**
  - *As built (numbering follows [12-m8-plan.md](12-m8-plan.md); M8.0 was the plan):*
  - ✅ **M8.1** *(done 2026-12-14)* `[tool.ruff]`: `E4, E7, E9, F, I, UP, B, SIM`, py312, `line-length = 120` (import wrapping only), `src = ["src"]`. 8 findings fixed (imports, PEP 695 generics in `llm.py`, `zip(strict=…)`, one justified `noqa`); `ruff check .` covers the whole repository.
  - ✅ **M8.2** *(done 2026-12-14)* `ci.yml` on PRs (and `workflow_call`/`workflow_dispatch`): `lint-test` (`uv sync --frozen`, `ruff check .`, `pytest`) and `image` (linux/amd64 build + `deploy/smoke-test.sh`, the M5.4 checks automated). No secrets, `contents: read`, actions pinned by SHA.
  - ✅ **M8.3** *(done 2026-12-14)* Base images pinned by tag + multi-arch digest; `.github/dependabot.yml` (weekly, Docker base images and Actions only).
  - ✅ **M8.4** *(you, done 2026-12-15)* WIF pool `github` + provider `github-actions` (condition: repository ID, `refs/heads/main`, `deploy.yml`, environment `production`); service account `github-deployer` (AR writer on `avivops`, `container.developer`, `workloadIdentityUser` for this repository only; no keys); AR cleanup policy (keep 10, delete > 30 days); environment `production` (branch `main` only, no reviewer).
  - ✅ **M8.5** *(done 2026-12-15)* `deploy/deploy.sh`: **keeps the paused or live state**. It never creates or deletes the Ingress, applies the Deployment with the new image in one rollout (`kubectl set image --local`), and if it was paused, verifies the rollout then scales back to 0 (also on failure); if live, checks HTTPS. `deploy.yml`: on push to `main` (paths filter) and on demand, `ci.yml` → WIF auth → build → smoke test → push `:<sha12>` → GKE credentials → `deploy.sh`; `concurrency: deploy-production`. *Deviation from the original task text:* `kubectl apply -f deploy/k8s` + `kubectl set image` would restart twice and first run the stale bootstrap tag.
  - ✅ **M8.6** *(done 2026-12-14)* Pre-merge checks: a real paused-path `deploy.sh` run from the laptop (~2½ min cold start, back to 0); the CI gate on a throwaway PR (red at Ruff, then red at the tests; `image` green).
  - ✅ **M8.7** *(done 2026-12-15)* Docs, limitations carried forward, PR.
  - ✅ **M8.8** *(done 2026-12-15)* The merge's deploy run (`6c73808`) passed end to end: WIF as `github-deployer`, push `:6c7380859dd3`, paused before → paused after, no LB. Dependabot ran. `main` ruleset (G9): `lint-test` + `image` required, no force push or deletion, no bypass. **Deferred:** one live-path deploy, to the certificate-renewal window or a demo (from about 2026-12-29).
- **Deliverables:** green pipeline; deploy by merge.
- **Dependencies:** M7 (needs the target environment), M8.1 can start right after M2.
- **External actions:** WIF setup, repo variables (project, region, cluster, AR repo), branch protection.
- **Technologies:** GitHub Actions, `google-github-actions/auth`, `get-gke-credentials`, Docker.
- **Acceptance criteria:** a trivial commit to `main` results in a new image SHA running in the cluster; failed tests block deploy; no GCP key stored in GitHub.
- **Testing:** the pipeline itself; deliberately failing test to verify the gate.

## M9 — E2E tests

- **Objective:** an automated test proves the deployed system reviews a real PR.
- **Why:** unit tests cannot prove GitHub → GKE → Anthropic → GitHub works together; this is the requirement's "basic E2E tests".
- **Tasks:**
  - *As built (numbering follows [13-m9-plan.md](13-m9-plan.md); M9.0 was the plan):*
  - ✅ **M9.1** *(done 2026-12-15)* `tests/e2e/run_e2e.py` (not collected by pytest; 38 offline tests): preflight (`/healthz` 200, unsigned webhook 401: the original M9.3), sweep of old `avivops-e2e/*` branches, docs PR, one App comment for the head SHA (failure/degraded/fallback fail), second push → same comment, cleanup on every path.
  - ✅ **M9.2** *(done 2026-12-15)* `deploy/workload.sh status|resume|pause [--dry-run]` (24 offline tests); resume waits up to 15 min for HTTPS.
  - ✅ **M9.3** *(you, done 2026-12-15)* Fine-grained token for `avivops-sandbox` only (expires 2027-03-15) as the `production` environment secret `E2E_GITHUB_TOKEN`; WIF condition widened to `e2e.yml`.
  - ✅ **M9.4** *(done 2026-12-15)* `e2e.yml`: `workflow_run` after a successful deploy + `workflow_dispatch`; jobs `state` → `e2e` (resume if paused) → `restore` (`always()`, pause if it was paused); shared concurrency group with `deploy.yml`.
  - ✅ **M9.5** *(done 2026-12-15)* Live run from the laptop: sandbox PR #6 reviewed in 11.2 s, same comment updated in 11.3 s (both `full`), cleaned up, paused with no LB left.
  - ✅ **M9.6** *(done 2026-12-15)* Docs, limitations, PR.
  - ✅ **M9.7** *(done 2026-12-15)* After the merge: the merge's deploy passed; the first automatic E2E failed at the resume check (404 from the LB's default backend right after a 200) and `restore` paused again (proven on a real failure). **M9.7a:** resume now needs 3 rounds in a row of `/healthz` 200 + unsigned webhook 401. Its merge's deploy failed on a race in the M8 smoke test (`docker logs | grep -q` under `pipefail`; 12/500 locally); **M9.7b** fixes it, adds a free token check and the install before the resume, and caps the resume wait at 900 s. The M9.7b merge's deploy and automatic E2E then **passed end to end** (sandbox PR #7: review 10.9 s, same comment updated 11.0 s, both `full`; paused again, no LB left). The cancelled-run test was skipped.
  - *Original task text:*
  - **M9.1** `tests/e2e/` script: in the test repo, create a branch with a tiny docs change (simple path, cheapest LLM run), open a PR, poll for the AvivOps comment whose marker matches the head SHA (timeout ~5 min), push a second commit and expect the comment to be **updated** for the new SHA, then close the PR and delete the branch.
  - **M9.2** `e2e.yml`: `workflow_dispatch` + after successful deploy; uses a fine-grained token scoped to the **test repo only** stored as an Actions secret.
  - **M9.3** Negative checks: unsigned POST → 401; `/healthz` 200.
- **Deliverables:** E2E workflow, green run.
- **Dependencies:** M8, external test-repo token.
- **Technologies:** GitHub REST API, GitHub Actions.
- **Acceptance criteria:** E2E passes against production; cleanup always runs; cost per run ≈ cents.
- **Testing:** this *is* the test. Real Anthropic calls — run on deploy/manual only, not on every PR (AGENTS.md: no paid calls in routine tests).

## M10 — Operational readiness & Phase 2 backlog

> ✅ **Done 2026-12-15. Phase 1 is complete.**

- **Objective:** you can tell when it's broken and know what to do.
- **Tasks:**
  - *As built (numbering follows [14-m10-plan.md](14-m10-plan.md); M10.0 was the plan):*
  - ✅ **M10.1** *(done 2026-12-15)* Cleanup: the local leftovers (`workflow.png`, root `__pycache__/`, `.DS_Store`) deleted; the 13 merged milestone branches deleted locally and on GitHub after checking each PR; every tracked file kept (`code_review_output.json`, `pr_input.json`, `analyze_pr.py`, `requirements.txt`, `docs/phases.md`, `langfuse/`).
  - ✅ **M10.2** *(done 2026-12-15)* `deploy/monitoring/alert-*.json` + offline tests: `avivops-error-logged` (log-match, `severity>=ERROR`, 1 email per 30 min), `avivops-container-restarts` (restart count up in 15 min), `avivops-left-running` (uptime > 3 h). "No successful job in 24 h" dropped (paused by default, nothing arrives).
  - ✅ **M10.3** *(you, done 2026-12-15)* Email channel and the three policies created (the API required a 60 s `duration` with `evaluationMissingData`, fixed in M10.3a); the ₪70 budget's alerts checked. **Skipped:** the Anthropic spend limit, for now.
  - ✅ **M10.4** *(done 2026-12-15)* Fire drill: a synthetic ERROR entry → email (a second try; the first came 3 min after the policy was created and opened no alert). Rollback rehearsed on the paused path: `deploy.sh` to `59461e6c75ad` and back to `5aa1878e9eb2`.
  - ✅ **M10.5** *(done 2026-12-15)* [`runbook.md`](runbook.md).
  - ✅ **M10.6** *(done 2026-12-15)* Main README: the current architecture (Mermaid), CI/CD, E2E, pause/resume, costs, the CLI.
  - ✅ **M10.7** *(done 2026-12-15)* Phase docs marked complete, PR. **The Phase 2 backlog was dropped** (your decision); architecture §9 lists the future extensions.
  - *Original task text:*
  - **M10.1** Log-based alerts: job failures > N in 15 min; no successful job in 24 h while deliveries arrive; pod restarts.
  - **M10.2** Billing budget alert (GCP) and spend limit/alert in the Anthropic Console.
  - **M10.3** `docs/avivops/phase-1/runbook.md`: deploy, rollback (`kubectl rollout undo`), rotate secrets, redeliver webhooks, read logs, common failures.
  - **M10.4** Update README (service mode, data processors, limitations) and write the Phase 2 backlog (durable queue, DB, multi-replica, public App, Check Runs, Terraform, staging).
- **Dependencies:** M9.
- **Acceptance criteria:** a forced failure (e.g. wrong Anthropic key in a test deployment) triggers an alert; rollback rehearsed once. *As met:* a synthetic ERROR entry triggered the email alert (no second environment for a real broken key); the rollback was rehearsed on the paused path.
- **Testing:** fire drills.

---

## Testing strategy summary

| Layer | What | Where it runs | Paid calls? |
|---|---|---|---|
| Unit | engine (existing 158), adapter, renderer, signature, filter, auth, client | CI on every PR | No |
| Integration | FastAPI app + queue + fake GitHub + fake engine | CI on every PR | No |
| Container smoke | image starts read-only as UID 10001, `/healthz` 200, unsigned webhook 401, clean SIGTERM, no secrets in logs (`deploy/smoke-test.sh`) | CI on every PR, and on the exact image before each push | No |
| Deployment verification | rollout status (readiness = `/healthz`) and the image check; HTTPS `/healthz` 200 + unsigned webhook 401 when live (`deploy/deploy.sh`) | deploy workflow | No |
| E2E | real PR in test repo → one App comment for the head SHA, updated in place on the next push; resume/pause around it (`e2e.yml`, `tests/e2e/run_e2e.py`) | after every successful deploy (`workflow_run`) / manual; never on PRs | Yes (≈ $0.03 a run) |
| E2E runner logic, `workload.sh` | offline: fake GitHub, fake kubectl/curl | CI on every PR | No |
| Alert policies | offline: the files in `deploy/monitoring/` (scope, thresholds, no channel or address) | CI on every PR | No |
| Alerting end to end | a synthetic ERROR log entry → email (runbook "Fire drill") | by hand | No |

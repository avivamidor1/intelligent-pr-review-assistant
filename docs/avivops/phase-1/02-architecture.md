# 02 — Phase 1 Architecture Proposal

> AvivOps Phase 1 · Step A · **approved 2026-12-13 and implemented in M0–M10 (Phase 1 complete, 2026-12-15)**; the "As built" notes in the decisions record where the implementation refined the proposal.

Guiding idea: **wrap, don't rewrite.** The review engine (`agent_workflow`) is already a well-tested library behind one call, `build_graph().invoke({"raw_pr": …})`. Phase 1 adds a thin, single-container web service around it that speaks GitHub on one side and calls the engine on the other.

---

## 1. Components and responsibilities

| # | Component | Responsibility | New? |
|---|---|---|---|
| 1 | **GitHub App "AvivOps"** | Identity of the product on GitHub. Users install it on repositories (= "registering" them). GitHub sends webhooks for those repositories; AvivOps gets short-lived, repo-scoped tokens. | External setup |
| 2 | **Edge**: static IP → GKE Ingress (Google external Application Load Balancer) with a Google-managed TLS certificate | Public HTTPS endpoint, TLS termination, health-checked routing to the pod | New (infra) |
| 3 | **Web layer** (FastAPI, in the pod) | `POST /webhooks/github`: verify signature, parse, filter, enqueue, answer `202` in milliseconds. `GET /healthz`, `GET /` (install page), `GET /github/setup` (post-install redirect). | New code |
| 4 | **Review worker** (in the same process) | A bounded in-process queue + small thread pool. Deduplicates deliveries, coalesces pushes to the same PR, runs one review job at a time per PR. | New code |
| 5 | **GitHub client** | App JWT → installation access token (cached ~1 h), PR metadata, PR files (paginated), repo context file, create/update comment. Retries/backoff on 5xx, 429 and secondary rate limits. | New code |
| 6 | **PR adapter** | Pure function: GitHub PR + files → the engine's `PRInput` dict (+ project context). | New code |
| 7 | **Review engine** | The existing LangGraph workflow, unchanged except for accepting `project_context` as input. | Existing |
| 8 | **Comment renderer** | Pure function: `ReviewOutput` (+ degraded/fallback/SHA) → GitHub-flavoured Markdown with a hidden marker. Neutralises `@mentions`, bounds size. | New code |
| 9 | **Logging** | Structured JSON logs on stdout → Cloud Logging (automatic on GKE). One correlation ID per delivery/job. | New code |
| 10 | **CI/CD** | GitHub Actions: test → build image → push to Artifact Registry → deploy to GKE → smoke test. Separate E2E workflow. | New |

Communication is deliberately boring: GitHub → HTTPS → pod; web layer → in-memory queue → worker threads; worker → GitHub REST API and Anthropic API over HTTPS. No message broker, no database.

---

## 2. High-level architecture diagram

```mermaid
flowchart LR
    subgraph GitHub
        U[Developer] -->|opens / pushes PR| R[(Repository with<br/>AvivOps App installed)]
        R -->|pull_request webhook<br/>HMAC-signed| WH
        API[GitHub REST API]
    end

    subgraph GCP["Google Cloud project"]
        DNS[DNS A record<br/>api.avivops.com] -.-> IP[Static global IP]
        IP --> LB[GKE Ingress / HTTPS LB<br/>Google-managed cert]
        subgraph GKE["GKE Autopilot cluster · namespace avivops"]
            subgraph POD["Pod (1 replica, 1 container)"]
                WH[FastAPI<br/>/webhooks/github] -->|enqueue job| Q[[Bounded in-memory queue]]
                Q --> W[Worker threads]
                W --> AD[PR adapter]
                AD --> ENG[LangGraph review engine<br/>agent_workflow]
                ENG --> RD[Comment renderer]
            end
        end
        LB --> WH
        SM[Secret Manager] -.->|mounted at start| POD
        AR[Artifact Registry] -.->|image| POD
        LOG[Cloud Logging]
        POD -.->|stdout JSON| LOG
    end

    W <-->|installation token,<br/>PR files, context, comment| API
    ENG <-->|Claude API| ANT[Anthropic]
    ENG -.->|optional, off in Phase 1| JEV[Jev / TypeSafe]

    subgraph CI["GitHub Actions"]
        T[test] --> B[build & push image] --> D[deploy to GKE] --> S[smoke test]
    end
    B -.-> AR
    D -.-> GKE
```

---

## 3. Sequence diagram — main PR review flow

```mermaid
sequenceDiagram
    autonumber
    participant Dev as Developer
    participant GH as GitHub
    participant WEB as AvivOps web (FastAPI)
    participant Q as Queue + worker
    participant API as GitHub REST API
    participant ENG as Review engine (LangGraph)
    participant CL as Claude API

    Dev->>GH: open PR / push commits
    GH->>WEB: POST /webhooks/github<br/>X-Hub-Signature-256, X-GitHub-Delivery, X-GitHub-Event
    WEB->>WEB: verify HMAC on raw body (constant-time)
    WEB->>WEB: filter: event=pull_request, action ∈ {opened, synchronize, reopened, ready_for_review}, not draft, installation allowed
    WEB->>WEB: dedupe by delivery ID
    WEB->>Q: enqueue {installation_id, repo, pr_number, head_sha, delivery_id}
    WEB-->>GH: 202 Accepted (well under 10 s)

    Q->>Q: coalesce: newer head_sha for same PR replaces queued job
    Q->>API: create installation token (App JWT) — cached ~1 h
    Q->>API: GET pull (title, body, author, base/head SHA, draft, state)
    Q->>Q: skip if PR closed or head_sha moved on
    Q->>API: GET pull files (paginated, ≤ 3000 files)
    Q->>API: GET .avivops/context.md at base ref (optional, 404 → default)
    Q->>ENG: invoke({raw_pr, project_context})
    ENG->>CL: 1–N calls (simple or complex path)
    ENG-->>Q: {output, degraded, fallback}
    Q->>Q: render Markdown + marker <!-- avivops:review -->
    Q->>API: find existing AvivOps comment on PR
    alt comment exists
        Q->>API: PATCH comment (update in place)
    else
        Q->>API: POST comment
    end
    Q->>Q: log job result (duration, route, risk, cost, degraded)
```

---

## 4. Architectural decisions

Each decision answers: problem · why needed · alternatives · why this option · ops implications · Phase 1 or deferred.

### D1 — Wrap the engine in one Python web service (FastAPI + Uvicorn)

- **Problem:** GitHub delivers events as HTTPS POSTs; the engine is a CLI.
- **Why:** something must listen, verify, and call the engine.
- **Alternatives:** rewrite as a different framework (no reason); serverless (Cloud Run / Cloud Functions — simpler, but the requirement is GKE); Flask/Django (fine, but less natural for typed request models); GitHub Actions running the CLI inside each customer repo (no SaaS, customer must hold our API key).
- **Why FastAPI:** typed, Pydantic-native (the engine already uses Pydantic v2), first-class `async` for the receiver while the engine stays sync in worker threads, tiny footprint.
- **Ops:** one process, one container, one port. Adds 2 dependencies (`fastapi`, `uvicorn`).
- **Phase:** 1.

### D2 — GitHub App (not OAuth App, not PAT, not Action)

- **Problem:** AvivOps must receive events from many repositories and act on them, with permission.
- **Why:** it is the integration and the onboarding.
- **Alternatives:** OAuth App (acts as a user; broad scopes; webhooks per repo by hand); Personal Access Token (one person's identity, doesn't scale, a security liability); repository webhooks configured manually per repo (bad onboarding).
- **Why GitHub App:** fine-grained permissions, one central webhook for all installations, installation = repo registration (the "simple way to connect repositories"), short-lived installation tokens scoped to the installed repos, comments appear as `avivops[bot]`, higher and per-installation rate limits. Works for PRs from forks too, because it reads via the base repository.
- **Ops:** an App private key (PEM) and a webhook secret to protect and rotate.
- **Phase:** 1. **Visibility (amended 2026-12-13):** the App must be installable by you *and* your partner, so it is **public** ("Any account"). "Only on this account" would block your partner's account. Cost control moves to an **installation allowlist**: the receiver accepts `pull_request` events only when the repository owner's numeric GitHub account ID (`repository.owner.id`, which never changes, unlike a login) is in `AVIVOPS_ALLOWED_ACCOUNT_IDS`. The list is **deny by default**: if it's empty, nothing is reviewed. Other installations are logged and ignored, so no tokens are minted and no LLM calls are made for them. *Alternative considered:* a GitHub organization that owns the App, with "Only on this account". It also works, but only for repositories inside that organization.

### D3 — Background execution: in-process bounded queue + thread pool

- **Problem:** a complex review takes ~40 s; GitHub expects a webhook response within 10 s and does not retry automatically on timeout.
- **Why:** we must acknowledge fast and work later.
- **Alternatives:**
  - Run synchronously in the request → timeouts, duplicate failures. ✗
  - FastAPI `BackgroundTasks` → unbounded, no coalescing, no backpressure.
  - Cloud Tasks / Pub/Sub → durable, retries, survives restarts; adds GCP resources, IAM, a push endpoint and at-least-once semantics to design for.
  - Celery/RQ + Redis → durable, but a broker and a worker deployment to run. Overkill now.
- **Why in-process:** meets Phase 1 with zero new infrastructure. Bounded (queue size + worker count from config) so the pod cannot be overwhelmed; when full, the receiver answers `503` so the failed delivery is visible and re-deliverable from the GitHub App settings.
- **Ops / known limitation:** jobs in flight or queued are **lost** if the pod restarts. Mitigations: graceful shutdown (stop accepting, drain in-flight up to `terminationGracePeriodSeconds`), the next push re-triggers a review, manual redelivery from GitHub. Requires **exactly 1 replica** (dedupe and coalescing state are in memory).
- **Seam for later:** the receiver depends on a tiny `JobQueue` interface (`submit(job)`), so swapping to Pub/Sub/Cloud Tasks + a separate worker Deployment later touches one module.
- **Phase:** in-process in 1; durable queue deferred (Phase 2 "reliable execution").

### D4 — No database in Phase 1

- **Problem:** what must be persisted?
- **Analysis:**
  | Data | Source of truth in Phase 1 |
  |---|---|
  | Which repos are registered | GitHub (App installations); webhooks only arrive for installed repos |
  | Installation tokens | Fetched on demand, cached in memory (valid ~1 h) |
  | "Already reviewed this SHA?" | The marker in our own PR comment (`<!-- avivops:review sha=… -->`) |
  | Duplicate deliveries | In-memory LRU of recent `X-GitHub-Delivery` IDs |
  | Job history / audit | Structured logs in Cloud Logging (30-day default retention) |
  | Per-repo settings | Optional file in the repository (`.avivops/context.md`) |
- **Alternatives:** Cloud SQL Postgres (jobs, tenants, history) — real value later for billing, dashboards, durable jobs, per-tenant settings; Firestore — similar.
- **Why none now:** nothing in Phase 1 *requires* it; it would add a managed resource, migrations, connection management, backups and a security surface.
- **Phase:** deferred. Introduce together with the durable queue and multi-tenant accounts.

### D5 — Delivery as one PR comment, updated in place

- **Problem:** how to show the review on the PR.
- **Alternatives:** new comment on every push (noisy); Pull Request Review API with inline comments (needs line mapping from findings — the engine's focus areas are file-level, not line-level); Check Run with summary (good UX, but the requirement says comments; can be added later).
- **Why:** an issue comment on the PR is the simplest, the requirement asks for comments, and updating one comment (found via the hidden marker) keeps the PR clean. The comment states the reviewed head SHA and whether the review was degraded or a fallback.
- **Safety:** model output is derived from untrusted PR text, so the renderer neutralises `@mentions` (prevents ping spam) and bounds the body (GitHub's comment limit is 65,536 characters).
- **Phase:** 1. Check Runs / inline comments deferred.

### D6 — Repository context: optional in-repo file, read from the base branch

- **Problem:** "analyse repository context" — today's context file is Flask-specific.
- **Alternatives:** clone the repository (heavy, disk, time, large surface); code search via API (useful later as agent tools, PLAN §4 already names this extension point); a database of per-repo settings (needs D4).
- **Why:** read `.avivops/context.md` from the **base** branch (so a PR cannot inject its own "context"), fall back to a short generic default. The file uses the same format as today's `project_context.md` (`## Core paths` + convention sections), so the engine logic is unchanged. Size-bounded.
- **Engine change:** `project_context` becomes an optional graph input (see 01-assessment §2). Requires a PLAN.md update.
- **Phase:** 1 (file + default). Richer repo context (read-repo-file tools, code search) deferred.
- **Decision 2026-12-13: Option B (layered, bounded auto-context)**, analysis in [05-m1-plan.md](05-m1-plan.md#part-1--repository-context-and-review-quality-d6). `.avivops/context.md` if present; otherwise a context assembled from the first AI-instruction file (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.cursorrules`), `CONTRIBUTING.md`, `README.md` (truncated), one manifest and the top-level file tree, all from the base branch, capped at ~24,000 characters, with the sources listed in the PR comment. No guessed core paths. The context is treated as untrusted reference data (implemented in M1.1).

### D7 — GKE Autopilot, one regional cluster, one Deployment with 1 replica

- **Problem:** requirement: run on GKE.
- **Alternatives:** GKE Standard (you manage node pools, more knobs, cheaper at high steady load); Cloud Run (not GKE).
- **Why Autopilot:** no node management, per-pod billing, secure defaults (Workload Identity on, shielded nodes), good for a single small workload and for learning Kubernetes objects without cluster-ops toil.
- **Ops:** Autopilot requires resource requests on pods; set requests like 0.5 vCPU / 1 GiB (reviews are I/O-bound). Check the GKE pricing page and the free-tier cluster-fee credit before creating.
- **As built (M6):** cluster `avivops`, regional `us-central1`, Regular channel; Deployment with `replicas: 1` and `strategy: Recreate` (never two pods, since dedupe and coalescing are in memory), requests 250m CPU / 1 GiB, memory limit 1 GiB, no CPU limit. Measured at 3m CPU / ~120 MiB; tuning in M10.
- **Phase:** 1. HPA / multiple replicas deferred (blocked by D3 anyway).

### D8 — Ingress + Google-managed certificate + reserved static IP

- **Problem:** GitHub must reach the service over HTTPS on a stable hostname.
- **Alternatives:** Gateway API (the newer Kubernetes API, also supported on GKE; slightly more objects); nginx-ingress + cert-manager/Let's Encrypt (more moving parts to run); `LoadBalancer` Service with TLS in the app (you manage certs).
- **Why:** GKE Ingress provisions a Google external Application Load Balancer; `ManagedCertificate` provisions and renews TLS automatically. Fewest components we operate.
- **Ops:** the certificate only becomes **Active** after the DNS A record points at the reserved IP (can take tens of minutes). The LB health check uses the pod's readiness probe path (`/healthz`).
- **As built (M7):** Ingress `avivops` (annotation `kubernetes.io/ingress.class: gce`; `spec.ingressClassName` isn't supported with managed certificates) on the global static IP `avivops-ip` (`34.117.122.90`), one host rule `api.avivops.com` → Service `avivops`; other hosts and the bare IP get GKE's default 404 backend. `ManagedCertificate` `avivops` (Google Trust Services, 45-day certificates). FrontendConfig: HTTP → HTTPS with 308. Container-native load balancing (NEGs; GKE adds the annotation by default on this Autopilot cluster). The LB health check is set **explicitly** in a BackendConfig (HTTP `/healthz` on 8080), because GKE derives it from the readiness probe only if pods exist when the Ingress is created, and the workload is usually paused. Uvicorn trusts `X-Forwarded-For` only from the Google Front End ranges and the LB's own IP (`FORWARDED_ALLOW_IPS`), so logs show the real client. DNS is a Cloud DNS zone in the same project.
- **Cost control (M7):** the LB isn't run 24/7. Pausing deletes only the Ingress (no forwarding-rule charges) and scales the pod to 0; the IP ($0.01/h while unattached) and the certificate are kept, and a resume takes ~5½ min (`deploy/k8s/README.md`).
- **Note (2026-12-14):** Google has put GKE Ingress in maintenance mode and recommends the Gateway API. Ingress stays for Phase 1; moving the edge to Gateway API + Certificate Manager is in the Phase 2 backlog (only the edge objects change).
- **Phase:** 1.

### D9 — Secrets in Secret Manager, mounted via the GKE Secret Manager add-on with Workload Identity

- **Problem:** the pod needs the Anthropic key, the GitHub App private key, the webhook secret and the App ID.
- **Alternatives:** plain Kubernetes Secrets created by hand with `kubectl create secret` (simple; secrets live in the cluster's etcd, encrypted at rest by Google; no audit/versioning of the source); environment variables in the manifest (✗ ends up in git); JSON service-account keys (✗ long-lived credentials).
- **Why:** Secret Manager gives versioning, IAM, audit logs and rotation; Workload Identity means the pod authenticates to Google with no key file.
- **Ops:** one Google service account (or direct Workload Identity principal) with `roles/secretmanager.secretAccessor` on just these secrets. Rotation = add a new version + restart the pod.
- **As built (M6):** no Google service account. `roles/secretmanager.secretAccessor` is granted on each of the three secrets directly to the Workload Identity principal of the KSA `avivops/avivops`. A `SecretProviderClass` (`versions/latest`) mounts them as read-only files at `/run/secrets/avivops/`, and the service reads them through `AVIVOPS_WEBHOOK_SECRET_FILE`, `ANTHROPIC_API_KEY_FILE` and `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH` (`X` and `X_FILE` are mutually exclusive; local runs keep using plain variables). No Kubernetes Secret and no Secret Sync; the pod spec holds no secret values. The App's client ID is a plain env var. The add-on's auto-rotation is off.
- **Phase:** 1. The fallback (a Kubernetes Secret from local files) wasn't needed.

### D10 — CI/CD with GitHub Actions + Workload Identity Federation + plain manifests

- **Problem:** test, build, publish and deploy reproducibly.
- **Alternatives:** Cloud Build (GCP-native, fine); Argo CD / Flux GitOps (great at scale, more to run); Helm/Kustomize (templating not needed for one Deployment); Terraform for infra (valuable later; Phase 1 infra is a handful of resources created once — documented `gcloud` commands are enough and more educational).
- **Why:** the code is on GitHub already; Actions is the requirement's example; WIF lets Actions deploy **without storing a GCP key**.
- **Flow:** on PR → tests; on push to `main` → tests → build image tagged with the commit SHA → push to Artifact Registry → `kubectl apply` + `kubectl set image` → `kubectl rollout status` → `curl https://<host>/healthz`.
- **As built (M8):** `ci.yml` on every PR (ruff over the repository, offline tests, a linux/amd64 build and the container smoke test; no secrets). `deploy.yml` on a merge to `main` that changes `src/`, dependencies, the Dockerfile, `deploy/` or the workflows, and on demand. It runs `ci.yml`, then in the GitHub environment `production`: WIF **through the service account `github-deployer`** (an access token for `docker login` needs a service account), build, smoke test of that exact image, push `:<12-hex SHA>`, GKE credentials, then `deploy/deploy.sh`. **Deploys keep the paused or live state:** the script never creates or deletes the Ingress, applies the Deployment with the new image in a single rollout (`kubectl set image --local … | kubectl apply`; not `apply` then `set image`, which would first restart on the stale bootstrap tag), verifies the rollout, then scales back to 0 if it was paused (also on failure) or checks HTTPS if it was live. One deploy at a time (`concurrency`). Because the manifest's tag is now only a bootstrap value, resume is `apply 60-ingress.yaml` + `scale --replicas=1`, never a whole-directory apply. Non-secret settings are committed in the workflow (not repository variables). Actions pinned by SHA, base images by digest, Dependabot for both. Details: [12-m8-plan.md](12-m8-plan.md).
- **As built (M9):** `e2e.yml` after every successful deploy (`workflow_run`) and on demand, never on PRs: it reads the workload's state, resumes if paused (`deploy/workload.sh`), runs `tests/e2e/run_e2e.py` against production (a docs PR in `avivops-sandbox` → one App comment for the head SHA → a second push updates the same comment → PR closed, branch deleted), and a separate `always()` job pauses again if it was paused. Same concurrency group as `deploy.yml`. Paid: ≈ $0.03 a run. Details: [13-m9-plan.md](13-m9-plan.md).
- **Phase:** 1. Terraform, staging environment, progressive delivery deferred.

### D11 — Observability: structured logs first

- **Problem:** know what happened to each PR event.
- **Alternatives:** Prometheus + Grafana (another stack to run); OpenTelemetry tracing to Cloud Trace (useful later); Langfuse in production (it holds full diffs — a data-handling decision, not a default).
- **Why:** GKE ships container stdout to Cloud Logging automatically. JSON logs with `delivery_id`, `installation_id`, `repo`, `pr`, `head_sha`, `job_id`, `route`, `risk_level`, `duration_ms`, `llm_cost_usd`, `outcome`. Log-based metrics/alerts can be built on them without new services. **Never** log diffs, PR bodies, tokens or keys.
- **Phase:** logs in 1; one or two log-based alerts in the operational milestone; metrics/tracing deferred.
- **As built (M10):** three Cloud Monitoring alert policies, kept as files in `deploy/monitoring/` and emailing one channel: `avivops-error-logged` (a log-match on `severity>=ERROR` from the container, at most one email per 30 min), `avivops-container-restarts` (GKE's restart count) and `avivops-left-running` (container uptime > 3 h, 4 h since M17, i.e. the LB was left up). Free GKE system metrics and a log-match condition only; no user-defined log-based metric. Proven with a synthetic ERROR entry. Operations: [runbook.md](runbook.md). Details: [14-m10-plan.md](14-m10-plan.md).

### D12 — GitHub client: `httpx` + `PyJWT[crypto]`, no GitHub SDK

- **Problem:** call ~6 GitHub endpoints and sign App JWTs (RS256).
- **Alternatives:** `githubkit` (typed, complete, App auth built in), `PyGithub` (popular, sync, broad).
- **Why:** `httpx` is already a dependency and already mocked in tests (`MockTransport`), the surface is tiny, and owning retries matches the project's "no unreviewed framework defaults" rule (PLAN §1.6). One new dependency (`PyJWT[crypto]`).
- **Phase:** 1.

### D13 — Jev stays off in production for Phase 1

- **Why:** it sends PR content to a second third party; without it the uncertain middle routes `complex` (safe, a few cents more). Keeps the data-processing story to one sub-processor (Anthropic). Re-enable deliberately later.

---

## 5. Proposed repository structure

Additive. The engine package stays where it is.

```
src/agent_workflow/              # unchanged engine (+ optional project_context input)
  default_project_context.md     # NEW: generic default context (no core paths)
src/avivops/                     # NEW: the service
  __init__.py
  __main__.py                    # container entrypoint: `python -m avivops`, reads PORT (M5.1)
  app.py                         # FastAPI app factory, routes, lifespan (start/stop worker)
  settings.py                    # env-based settings (pydantic), validated; `*_FILE` secrets (M6.1)
  logging.py                     # JSON log formatter, correlation IDs; Uvicorn log config (M6.2)
  webhooks.py                    # signature verification, event parsing and filtering
  queue.py                       # JobQueue: bounded queue, worker threads, dedupe, coalescing
  review_job.py                  # orchestrates one job: fetch → adapt → engine → render → post
  github_auth.py                 # App JWT, installation token cache
  github_http.py                 # shared transport: headers, timeouts, retries, rate limits, errors (M3.3a)
  github_client.py               # REST calls for one repository, pagination, 401 renewal
  dry_run.py                     # M3.4 tool: fetch a PR as the App, print PRInput (no LLM, no writes)
  adapter.py                     # GitHub PR + files → PRInput dict
  context.py                     # repository context from the base branch (D6, M1.3)
  render.py                      # ReviewOutput → Markdown comment
tests/test_pipeline.py           # unchanged
tests/avivops/                   # NEW: unit + integration tests (offline), recorded payload fixtures
tests/e2e/                       # NEW: run_e2e.py (paid, not collected by pytest) + its offline tests (M9.1)
Dockerfile, .dockerignore        # NEW
deploy/k8s/                      # NEW: 00-namespace, 10-serviceaccount, 20-secretproviderclass,
                                 #      30-deployment, 40-service, README (M6); 35-backendconfig,
                                 #      50-managedcertificate, 51-frontendconfig, 60-ingress (M7)
.github/workflows/ci.yml         # NEW: ruff, offline tests, image build + smoke test on PRs (M8.2)
.github/workflows/deploy.yml     # NEW: ci → build → smoke → push :<sha12> → deploy.sh, on main (M8.5)
.github/dependabot.yml           # NEW: weekly base-image and Actions updates (M8.3)
deploy/smoke-test.sh             # NEW: container smoke test, run by CI (M8.2)
deploy/deploy.sh                 # NEW: state-preserving deploy, run by deploy.yml or by hand (M8.5)
deploy/artifact-registry-cleanup.json  # NEW: AR cleanup policy, applied by hand (M8.4)
.github/workflows/e2e.yml        # NEW: state → resume if paused → E2E → restore, after deploy / on demand (M9.4)
deploy/workload.sh               # NEW: status / resume / pause, run by e2e.yml or by hand (M9.2)
deploy/monitoring/               # NEW: alert-*.json, Cloud Monitoring alert policies, created by hand (M10.2)
docs/avivops/phase-1/            # THIS documentation (+ runbook.md, M10.5)
```

Why `src/avivops` as a separate package: it keeps the engine free of web/GitHub concerns (the CLI and the service are two front-ends to the same library) and makes the dependency direction one-way: `avivops → agent_workflow`, never the reverse.

---

## 6. Data flow and persistence

```
GitHub webhook (JSON, ~10–100 KB)  →  memory only (job: ids + numbers, no PR content)
GitHub API (PR + patches)          →  memory only, for the duration of one job
Anthropic API                      ←  PR content (titles, descriptions, patches, context file)
GitHub comment                     ←  rendered review
Cloud Logging                      ←  metadata only (ids, route, risk, cost, durations, errors)
```

Nothing is written to disk; the container filesystem can be read-only. **Data processors:** GitHub, Google Cloud, Anthropic (and Jev only if enabled). This must be stated on the install page.

---

## 7. Security boundaries

| Boundary | Threat | Control |
|---|---|---|
| Internet → LB | Eavesdropping, spoofing | HTTPS only (managed cert); HTTP→HTTPS 308 redirect at the LB; only the host `api.avivops.com` reaches the app *(M7)*. The client IP is taken from `X-Forwarded-For` only behind trusted Google Front Ends, and is used for logging only |
| LB → `/webhooks/github` | Forged events, replay, oversized bodies | HMAC-SHA256 over the **raw body** with the webhook secret, constant-time compare; reject missing/invalid signature with 401; body-size limit; delivery-ID dedupe |
| Who can trigger paid reviews | Cost abuse by unknown installers (the App is public) | **Required** allowlist of account IDs (`repository.owner.id`), deny by default, checked before any token is minted or job enqueued |
| AvivOps → GitHub | Token leakage, over-privilege | Minimal App permissions; installation tokens are short-lived, never logged, kept in memory; private key only in Secret Manager |
| PR content → LLM | Prompt injection | Existing engine defences (data blocks, injection scan, validation, evidence guards) |
| PR content → repo context | A PR rewriting its own review instructions | Context file read from the **base** ref, size-bounded |
| LLM output → GitHub comment | Mention spam, Markdown/HTML abuse, oversized body | Renderer neutralises `@`, escapes/limits content, hard length cap |
| Pod → Google APIs | Stolen keys | Workload Identity (no key files); least-privilege IAM |
| CI → GCP | Long-lived deploy keys; a PR, fork or other workflow deploying | Workload Identity Federation, no key anywhere *(M8)*. The provider admits only GitHub OIDC tokens for this repository's **numeric ID**, `refs/heads/main`, the `deploy.yml` or (since M9) `e2e.yml` workflow and the environment `production` (branch policy `main`); only the deploy job and the three E2E jobs request `id-token`. They impersonate `github-deployer`: Artifact Registry writer on one repository, GKE developer. `ci.yml` has no secrets and `contents: read`; actions pinned by SHA; no `pull_request_target` |
| E2E → test repository *(M9)* | A leaked token acting on your repositories; paid runs on untrusted code | Fine-grained token for **`avivops-sandbox` only** (Contents and Pull requests R/W), 90-day expiry (2027-03-15). Stored as an environment secret of `production`, so only jobs on `main` can read it; read by one step through `env:`, never printed. `e2e.yml` has no `pull_request` trigger; the E2E only touches `avivops-e2e/*` branches |
| Logs | Secret/data leakage | Metadata-only logging policy; tests assert no token/diff in log records |
| Container | Escalation | Non-root user, read-only root filesystem, no shell tools needed, minimal base image |

Auth model in Phase 1: **there are no AvivOps user accounts.** GitHub is the identity and authorization provider: only someone with admin rights on a repository/org can install the App there. No login page, no sessions — deliberately.

---

## 8. Failure-handling strategy

| Failure | Behaviour |
|---|---|
| Invalid/missing signature | `401`, logged (no body) |
| Unsupported event/action, draft PR, closed PR | `204`/`200` "ignored", logged at debug |
| Duplicate delivery ID | `200` "duplicate", not re-enqueued |
| Queue full | `503` → visible as failed delivery in GitHub; can be redelivered |
| Newer push while a job for the same PR is queued | Older queued job replaced (coalescing) |
| Newer push while a job is running | The running job is flagged as superseded: it stops before the engine if it hasn't reached it, and otherwise finishes and skips posting; before posting it also re-checks the PR head SHA (the newer job will post). *(M4)* |
| GitHub API 5xx / 429 / secondary rate limit | Bounded retries with backoff, honouring `Retry-After`; then job fails and is logged |
| GitHub API 404 (PR deleted, App uninstalled) | Job dropped, logged |
| Patch missing for a file (too large/binary) | Engine treats it as malformed → complex path, confidence capped (existing) |
| Huge PR (> 3000 files, API limit) | Review what the API returns; comment states the limit |
| Engine degraded / fallback | Post the review with a visible "degraded"/"rule-based fallback" note |
| Engine fatal (e.g. Anthropic 401, bug) | Post a short "AvivOps could not review this commit" comment with the job ID, marked `state=failed` so the same commit is retried later; log the error type and stack frames, never the message (it can quote PR content) *(M4)* |
| Comment post fails | Retry; if it still fails, log with severity ERROR (review is lost; next push retries) |
| Pod SIGTERM (deploy, eviction) | Stop accepting (readiness → fail), drain in-flight jobs up to grace period; queued jobs lost (Phase 1 limitation, D3). *As verified in M7.3:* Uvicorn closes its listening socket before the lifespan drain, so `/healthz` and webhooks are refused during the drain, and the probes and LB health check fail. With one replica, deliveries during a restart get a 502 from the LB; redeliver or push again |
| Missing/invalid configuration at startup | Process exits immediately → pod CrashLoopBackOff, visible in `kubectl` and logs (fail fast) |

Every job has an overall deadline (`AVIVOPS_JOB_TIMEOUT_S`, 10 minutes by default). *As built in M4:* it's checked between the job's steps; Python can't stop a thread, so a running engine call isn't interrupted and is bounded by the Anthropic SDK's own timeouts and retries. Isolating the engine (a subprocess or a separate worker Deployment) belongs to the Phase 2 durable-queue work.

---

## 9. Phase 1 vs. future extensions

| Concern | Phase 1 | Later (not now) |
|---|---|---|
| Execution | In-process queue, 1 replica | Pub/Sub or Cloud Tasks, separate worker Deployment, HPA on queue depth |
| Persistence | None (GitHub + logs) | Cloud SQL: tenants, installations, jobs, review history, settings |
| Multi-tenancy | Per-installation scoping in code, App private to your account | Public App, tenant records, quotas, per-tenant model keys, namespace/project isolation for enterprise |
| Delivery | One updated PR comment | Check Runs, inline review comments, `/avivops review` command |
| Repo context | `.avivops/context.md` + default | Read-repo-file and code-search tools for the agent |
| Observability | JSON logs, 1–2 log-based alerts, budget alert | Metrics (Prometheus/Managed Service), tracing, SLOs, Langfuse with a data policy |
| Infra as code | Documented `gcloud` commands + YAML | Terraform |
| Environments | One (prod) + test repo | Staging cluster/namespace, promotion |
| Security | Secret Manager, WI, WIF, HMAC | Key rotation automation, Binary Authorization, Cloud Armor, VPC-SC |

**Choices that keep the future open:** the `JobQueue` seam (D3), the engine/service package split, installation ID carried through every job and log line, settings via environment, stateless pods except the in-memory queue.

# 06 — M2 plan (Step B): service skeleton & webhook receiver

> Written 2026-12-14 · **Status: approved 2026-12-14; M2.1–M2.5 ✅ 2026-12-14. M2 complete.** Implementation notes at the end.
> Branch: `avivops/m2-webhook-service` (from `main` at `2868139`).

## Goal
A running FastAPI service that receives GitHub webhooks and answers in milliseconds. It checks the signature first, then filters the event. A `pull_request` event worth reviewing, from an allowlisted account, becomes a **recorded job**. Nothing calls GitHub or the LLM yet: the worker, the GitHub client and the review pipeline come in M3/M4.

Deliverable: `uv run uvicorn avivops.app:app` serves `GET /healthz` and `POST /webhooks/github`.

## Request flow (what M2 builds)

```
POST /webhooks/github
  1. body size        > limit                         → 413   (read as a stream, stopped at the limit)
  2. signature        missing / malformed / wrong     → 401   (HMAC-SHA256 over the raw body, constant-time)
  3. headers + JSON   missing event/delivery id, bad JSON → 400
  4. dedupe           delivery id already handled     → 200 {"status":"duplicate"}
  5. filter           ping / installation* → 200 log only; other events/actions, draft, closed → 200 {"status":"ignored", reason}
  6. allowlist        repository.owner.id not allowed → 200 {"status":"ignored","reason":"account_not_allowed"}
  7. enqueue          queue full                      → 503 (delivery id NOT recorded, so a redelivery works)
                      ok                              → 202 {"status":"queued","job_id":…}
```

Two choices in this order, to approve with the plan:
- **The signature is checked before anything is parsed**, so unauthenticated input never reaches the JSON parser or the logs.
- **A delivery ID is recorded only after its outcome is final** (queued, ignored or not allowed), never after a 503. GitHub keeps the same `X-GitHub-Delivery` ID on manual redelivery, so recording it on 503 would make the redelivery look like a duplicate.

## Subtasks (in order)

| # | Subtask | Purpose | Files | Depends on |
|---|---|---|---|---|
| **M2.1** | **Dependencies, settings, app, logging.** Add `fastapi` and `uvicorn` (below). `settings.py`: a Pydantic model read from the environment, validated at startup (fail fast). `app.py`: `create_app(settings=None, queue=None)` + module-level `app`; settings are loaded in the lifespan, so importing the module never needs env vars, and a bad config stops the process at startup. `GET /healthz` → `200 {"status":"ok"}`. `logging.py`: JSON lines on stdout, fixed field names (D11). | The process exists, is configured safely and logs in the format Cloud Logging will read | `pyproject.toml`, `uv.lock`, `src/avivops/{settings,app,logging}.py`, `tests/avivops/test_settings.py`, `tests/avivops/test_app.py` | — |
| **M2.2** | **Signature and request checks** in `webhooks.py`: read the raw body with a byte limit (413), verify `X-Hub-Signature-256` (`sha256=<hex>`) with `hmac.compare_digest` (401), require `X-GitHub-Event` and `X-GitHub-Delivery`, parse JSON (400). The route answers `202` for any verified request for now. | The security gate: nothing unauthenticated gets further | `src/avivops/webhooks.py`, `app.py`, `tests/avivops/test_webhooks.py` | M2.1 |
| **M2.3** | **Event filter and allowlist.** A pure function `classify(event, payload, settings) -> Decision` (review / log-only / ignored + reason). `pull_request` with `opened`, `synchronize`, `reopened`, `ready_for_review` → review; draft or not `open` → ignored. `ping`, `installation`, `installation_repositories` → logged (installation ID, account ID, action), nothing else. Everything else → ignored. **Allowlist:** `repository.owner.id` must be in `AVIVOPS_ALLOWED_ACCOUNT_IDS`; empty list = nothing is reviewed. The payload fields read are validated with small Pydantic models, like the M1 adapter; a malformed `pull_request` payload → ignored with reason `malformed_payload`, not a 500. | Only wanted, paid-for reviews get through | `webhooks.py`, `tests/avivops/test_filter.py`, `tests/avivops/fixtures/webhooks/*.json` | M2.2 |
| **M2.4** | **Dedupe and job queue stub** in `queue.py`: `DeliveryDedupe` (bounded LRU of delivery IDs, thread-safe), a `ReviewJob` dataclass (IDs and numbers only: `job_id`, `delivery_id`, `installation_id`, `repo_full_name`, `repo_id`, `owner_id`, `pr_number`, `head_sha`, `action`; no PR content), a `JobQueue` protocol with `submit(job)` that may raise `QueueFull`, and `RecordingJobQueue`, which just keeps the jobs (M4 replaces it with the bounded thread pool, D3). Wire the full flow above. | Acceptance criteria end to end; the seam M4 plugs into | `src/avivops/queue.py`, `app.py`, `tests/avivops/test_queue.py`, `tests/avivops/test_webhook_flow.py` | M2.3 |
| **M2.5** | **Docs.** This file's implementation notes, roadmap tracker (M2 ✅), README status, 02-architecture §5 if a file moved. | Docs match the code | `docs/avivops/phase-1/*` | M2.1–M2.4 |

Each subtask: Step C explanation → your OK → code + tests → `uv run pytest` + `ruff` → one commit.

## Settings (M2.1)

| Variable | Required | Default | Validation |
|---|---|---|---|
| `AVIVOPS_WEBHOOK_SECRET` | **yes** | — | non-empty, ≥ 16 characters (a short secret is a config mistake) |
| `AVIVOPS_ALLOWED_ACCOUNT_IDS` | **yes** | — | comma-separated positive integers; may be empty → nothing reviewed, and a startup warning says so; any non-integer → startup error |
| `AVIVOPS_MAX_BODY_BYTES` | no | 26,214,400 (25 MiB, GitHub's payload cap) | positive int |
| `AVIVOPS_DEDUPE_SIZE` | no | 10,000 | positive int |
| `AVIVOPS_LOG_LEVEL` | no | `INFO` | a standard level name |

Why the allowlist variable must be **set** even though it may be empty: a deploy that forgets it fails at startup and is visible, instead of silently reviewing nothing. Deny-by-default still holds: an empty list allows no one. (Alternative: unset = empty. Tell me if you prefer it.)

The secret is a `SecretStr`, so it never appears in a `repr`, a log line or an error message.

## New dependencies (M2.1)

- **`fastapi`** (runtime) — the web framework chosen in D1: typed routes, Pydantic-native (the engine already uses Pydantic v2), async receiver while the engine stays sync in threads. It brings `starlette` (the ASGI toolkit underneath) and `annotated-types`/`typing-extensions`, which are mostly here already. Its `TestClient` uses `httpx`, already a dependency, so tests need nothing extra.
- **`uvicorn`** (runtime) — the ASGI server that runs the app: `uvicorn avivops.app:app`. Plain `uvicorn`, **not** `uvicorn[standard]`: the extras (`uvloop`, `httptools`, `watchfiles`, `websockets`) are speed-ups and dev reload we don't need for a few webhooks per minute; adding them later is one line. It brings `click` and `h11`.
- **Not added:** `pydantic-settings`. Five env variables don't justify a dependency; a plain Pydantic model fed from `os.environ` does the same validation.

I'll check the current versions and APIs (lifespan, `TestClient`, reading the request stream) against up-to-date docs before writing M2.1.

## Logging (M2.1, used from M2.2 on)
- One JSON object per line on stdout: `ts`, `level`, `logger`, `msg`, plus a fixed set of optional fields (`delivery_id`, `event`, `action`, `installation_id`, `account_id`, `repo`, `pr`, `head_sha`, `job_id`, `outcome`, `reason`, `status`). Unknown extras are dropped, not printed, so nobody can log a payload by accident.
- **Never logged:** the body, the signature header, the secret, PR titles/bodies/diffs. A test captures the log records of a full request and asserts the secret and body text are absent.
- Uvicorn's access log stays as is for now (it logs method, path and status, no bodies). Making it JSON too belongs to M5/M6, when we see it in Cloud Logging.

## Test fixtures
There is no GitHub App yet (M3.1), so there are no real deliveries to record. The fixtures in `tests/avivops/fixtures/webhooks/` are **hand-built from GitHub's documented payload shape**, trimmed to the fields we read plus a few realistic neighbours: `pull_request` opened / synchronize / reopened / ready_for_review / closed / draft / labeled, `ping`, `installation` created. Tests sign them with a test secret. In M4 (smee.io), we capture real deliveries and replace or add to them; that's noted as a limitation until then.

## Acceptance criteria
1. Valid signed `pull_request` `opened` from an allowlisted account → `202` and exactly one recorded `ReviewJob` with the right IDs, numbers and head SHA.
2. Missing, malformed or wrong signature → `401`, no job, nothing parsed. A body signed with another secret → `401`.
3. Body over the limit → `413`, no job, whether or not `Content-Length` is sent.
4. Ignored events (other actions, draft, closed, other event types), `ping` and `installation*` → `2xx`, no job.
5. Account not on the allowlist, and **empty allowlist** → `2xx`, no job.
6. The same delivery ID twice → second answer `200 duplicate`, still one job. A delivery that got `503` (queue full) → redelivery with the same ID is accepted.
7. Missing or invalid required settings → the app fails at startup with a message naming the variable (but never printing the secret).
8. No log record contains the secret, the signature or payload text.
9. `uv run uvicorn avivops.app:app` starts with the env set; `curl /healthz` → 200; a signed `curl` to `/webhooks/github` → 202 (manual check, local, free).
10. `uv run pytest` passes (all existing tests + new ones); `uv run ruff check src/avivops tests/avivops` is clean.

## How we'll verify
- Automated: FastAPI `TestClient` tests through the real app (signatures computed in the test), plus unit tests of the pure parts (signature, filter, dedupe, settings). All offline; **no paid API calls**.
- Manual (me, then optionally you): start uvicorn locally, `curl` `/healthz`, and send a signed fixture with a small script (`openssl dgst -sha256 -hmac`) to see `202` and the JSON log lines.

## Out of scope for M2 (later milestones)
Worker threads, coalescing and graceful drain (M4, D3) · GitHub auth and API calls (M3) · readiness endpoint and SIGTERM handling (M4/M6) · install page `GET /` and `GET /github/setup` (later, with the public App) · Docker (M5).

## Risks
- **Fixture realism** (above), until M4.
- **Reading the body as a stream** to enforce the limit relies on Starlette's request API; I'll test both with and without `Content-Length`, and with a lying `Content-Length`.
- **Module-level `app` with lazy settings:** tests must inject settings and the queue through `create_app`, never through env side effects. That keeps the tests independent of the developer's shell.

---

## Implementation notes (M2.1–M2.4 — 2026-12-14)

What was built differs from the plan above in these details, each approved in its Step C or found by a test:

- **Test client dependency:** Starlette 1.10's `TestClient` expects `httpx2`, and warns that using `httpx` is deprecated. `httpx2` is in the **dev** group only; the runtime keeps the engine's `httpx`. Versions at the time: `fastapi` 0.168.0 (which now also brings `opentelemetry-api`, inactive unless tracing is configured), `starlette` 1.10.0, `uvicorn` 0.56.0.
- **No API docs pages:** `/docs`, `/redoc` and `/openapi.json` are turned off; the service has two machine-facing endpoints.
- **Responses:** `202 {"status":"queued","job_id"}` · `200 {"status":"duplicate"}` · `200 {"status":"logged"}` (`ping`, `installation*`) · `200 {"status":"ignored","reason"}` · `400`/`401`/`413` `{"status":"rejected","reason"}` · `503 {"status":"rejected","reason":"queue_full"}`. Ignored events answer `200`, not `204`, so the reason is visible in GitHub's delivery log.
- **Ignored reasons:** `unsupported_event`, `unsupported_action`, `malformed_payload`, `account_not_allowed`, `pr_not_open`, `draft`, checked in that order. The allowlist comes **before** the draft and state checks, so nothing about a non-allowlisted account's PRs is considered further.
- **Strict payload models:** the Pydantic models for the fields read run in strict mode. A test showed that lax mode accepted `"55501"` as an ID and `"yes"` as a draft flag. A malformed `pull_request` payload is `200 ignored: malformed_payload`, and the log names the bad fields (e.g. `pull_request.head.sha`), never their values.
- **Header values:** `X-GitHub-Event` and `X-GitHub-Delivery` must be 1–100 characters of `[A-Za-z0-9_.-]`, otherwise `400`. Rejected requests log the delivery ID only if it has that shape, so nothing unverified is echoed into the logs.
- **Dedupe:** the delivery ID is claimed right after the request checks and **before** the filter, so a repeated delivery is `duplicate` whatever it was (also a repeated `ping`). A request that fails the signature check claims nothing. Claim = check and record in one locked step; it's released only on `503`.
- **`RecordingJobQueue` is capped at 1,000 jobs**, so an M2 build left running can't grow forever; past that it answers `503`. M4 replaces it.
- **Log fields** added to the allowlist in `logging.py`: `allowed` (is this account on the allowlist; on `installation*` lines it's how you check the IDs) and `fields` (names of malformed fields). Log level names: `severity` is used instead of `level`, because it's the field Cloud Logging reads.
- **Settings:** `load_settings` re-raises Pydantic errors as `SettingsError` with the variable names only (`from None`), because Pydantic's message can contain the input value.
- **Lint:** `ruff check src/avivops tests/avivops` is clean. `ruff format` isn't used: the M1 files don't follow it either, and reformatting them belongs to M8.1.
- **Tests:** 351 pass (158 engine + 193 AvivOps, 95 of them new in M2). A shared `tests/avivops/conftest.py` signs requests with a test secret.
- **Fixtures:** `tests/avivops/fixtures/webhooks/` are hand-built (see its README); M4 captures real deliveries.
- **Checked by hand on a real `uvicorn`:** `/healthz`; a bad config exits with code 3 and names the variable; signed fixtures sent with `curl` + `openssl` gave `202 queued`, `200 duplicate`, `200 ignored: draft`, `200 logged`, and a wrong signature `401`, with the JSON log lines shown in the PR.

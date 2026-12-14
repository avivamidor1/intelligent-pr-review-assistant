# 08 — M4 plan (Step B): review pipeline + local end-to-end

> Written 2026-12-14 · **Status: approved 2026-12-14, with all 8 decisions (decision 6: option a, cost and route logging deferred to M10). M4.0–M4.5 ✅ 2026-12-14. M4 complete.** Implementation notes and E2E results at the end.
> Branch: `avivops/m4-review-pipeline` (from `main` at `a85dfb2`).

## Goal
Opening or updating a PR in the test repository produces **one AvivOps comment**, updated in place on every push, with the service running on your laptop and GitHub's webhooks forwarded through smee.io.

M4 replaces M2's `RecordingJobQueue` with the real worker queue (D3), adds the job that runs one review end to end (architecture §3, §8), wires both into the service's startup and shutdown, and proves the loop once against real GitHub and the real engine.

Deliverables: `src/avivops/queue.py` (worker queue), `src/avivops/review_job.py`, the service wiring in `app.py`/`settings.py`, offline unit and integration tests, one recorded local E2E run.

## The job (what M4.2 builds)

```
ReviewJob (IDs only, from the webhook)
  1. token        installation token scoped to job.repo_id (M3, cached)
  2. PR           GET pull → base repo must be job.repo_id/full name
                  closed → skip "pr_closed" · draft → skip "draft" · head ≠ job.head_sha → skip "stale"
  3. comments     list comments → ours = App-authored (performed_via_github_app.client_id
                  == our client ID) AND starting with our marker
                  ours already reviewed this head SHA (not a failure notice) → skip "already_reviewed"
  4. files        list PR files (≤ 3,000) → adapter (M1.4) → PRInput + notes
  5. context      tree at base SHA → files_to_fetch → file texts at base SHA → build_context (M1.3)
  6. superseded?  a newer job for this PR arrived → skip "superseded" (before paying for the LLM)
  7. engine       compiled graph .invoke({raw_pr, project_context}) → {output, degraded, fallback}
                  raises (Anthropic 401, a bug) → outcome "fatal" → failure notice (render_failure)
  8. render       render_review(output, head_sha, degraded, fallback, provenance, notes)
  9. stale check  superseded flag, then GET pull again: closed or head moved → skip "stale", post nothing
 10. upsert       ours exists → PATCH it · else POST a new comment
 11. log          one line: outcome, reason, duration_ms, risk_level, degraded, fallback, comment_id
```

### Outcome mapping (architecture §8)

| Outcome | When | Comment | Log level |
|---|---|---|---|
| `full` / `degraded` / `fallback` | engine returned a review | posted / updated | INFO (WARNING for degraded/fallback) |
| `skipped` + reason | `pr_closed`, `draft`, `stale`, `already_reviewed`, `superseded`, `not_found` (PR deleted, App uninstalled) | none | INFO |
| `fatal` | engine raised, or returned no output | **failure notice** (job ID as reference), posted / updated | ERROR |
| `github_error` | a GitHub call failed after the transport's retries (5xx, rate limit, …) | none (GitHub is the thing that failed); the next push retries | ERROR |
| `adapter_error` | GitHub's data didn't fit `PRInput` (e.g. a PR with no files) | none | WARNING |
| `timeout` | the job's deadline passed at a step boundary (below) | none | ERROR |

## Subtasks (in order)

| # | Subtask | Purpose | Files | Depends on |
|---|---|---|---|---|
| **M4.0** | Commit this plan. | Record the approved plan, as in M2/M3 | `docs/avivops/phase-1/08-m4-plan.md` | your approval |
| **M4.1** | **Worker queue.** `WorkerQueue` in `queue.py`, implementing the M2 `JobQueue` seam: a bounded set of pending jobs, N worker threads, **per-PR coalescing** (a newer job for a PR that's still waiting replaces the older one in place, so it never counts twice against the bound), **one job at a time per PR** (a job for a PR that's running waits), a **superseded flag** set on the running job when a newer one for its PR arrives, and **graceful shutdown** (stop accepting → drop waiting jobs, each logged → wait for running jobs up to the drain timeout). Workers call an injected `handler(job, superseded)`; an exception in it is logged (type + stack frames, see "Logging") and the worker carries on. New settings below. `RecordingJobQueue` stays for tests. | Background execution with backpressure (D3) | `queue.py`, `settings.py`, `logging.py` (fields), `tests/avivops/test_worker_queue.py`, `tests/avivops/test_settings.py` | — |
| **M4.2** | **Review job.** `review_job.py`: `ReviewRunner(http, tokens, app_client_id, engine, clock)` with `run(job, superseded) -> JobResult`, the flow and outcome mapping above. The engine is an injected callable (the compiled graph in the service, a fake in tests). One small renderer change: `render_failure` writes `…sha=<sha> state=failed -->` and `parse_marker` returns the SHA and whether it was a failure notice, so a failure never blocks a retry of the same commit (see Decisions). Unit tests with an `httpx.MockTransport` fake GitHub and a fake engine. | One review, end to end, with every §8 failure mapped | `review_job.py`, `render.py`, `logging.py`, `tests/avivops/test_review_job.py`, `tests/avivops/test_render.py` | M4.1 (handler shape), M3, M1 |
| **M4.3** | **Service wiring + integration tests.** The lifespan now loads, **fail fast**: `Settings`, `GitHubAppSettings` (client ID + parsed private key) and a non-empty `ANTHROPIC_API_KEY`. It creates one shared `httpx.Client`, one `InstallationTokenProvider`, the compiled graph (once), the `ReviewRunner` and the `WorkerQueue`; on shutdown it drains the queue and closes the HTTP client. `create_app` keeps injection points (settings, app settings, queue, engine, transport) so tests never need env vars, keys or the network. Integration tests through `TestClient`: signed webhook → comment created; `synchronize` → the **same** comment updated with the new SHA; rapid double push → one comment, for the latest SHA; stale skip; fatal engine → failure notice; a look-alike comment by another author is never edited; startup fails on a missing App setting or Anthropic key; no token, key, secret or PR text in any log record. | The acceptance criteria, offline | `app.py`, `settings.py`, `tests/avivops/test_service_flow.py`, `tests/avivops/test_app.py`, `.env.example` | M4.1, M4.2 |
| **M4.4** | **Local E2E (manual, paid: a few cents).** `uv run --env-file .env uvicorn avivops.app:app --port 8000` + `npx smee-client --url <smee URL> --target http://localhost:8000/webhooks/github`. In the test repository: open a tiny PR → one comment; push → same comment updated; two pushes in quick succession → one review for the last SHA; close/reopen → `already_reviewed` skip; then a run with a deliberately invalid `ANTHROPIC_API_KEY` (free: rejected with 401) → failure notice. Also: capture one real `pull_request` delivery, strip it to the fields we read plus neighbours, add it to `tests/avivops/fixtures/webhooks/` and test `classify` on it (closes M2's "hand-built fixtures" limitation). | Proves the whole product loop before any cloud work | `tests/avivops/fixtures/webhooks/`, `tests/avivops/test_filter.py` (the fixture test); results in the docs | M4.3, **your external items (below)** |
| **M4.5** | **Docs.** Implementation notes in this file, roadmap tracker (M4 ✅), README status, 02-architecture (§5 file list; §8 if behaviour was refined), checklist (G3 done, how to run locally), `.env.example`. | Docs match the code | `docs/avivops/phase-1/*`, `.env.example` | M4.1–M4.4 |

Each subtask (as you asked: no separate Step C): implement → `uv run pytest` + `uv run ruff check src/avivops tests/avivops` → one commit → short summary → wait for your "continue".

## New settings (M4.1)

| Variable | Default | Validation | Why |
|---|---|---|---|
| `AVIVOPS_WORKERS` | 2 | 1–8 | Reviews are I/O-bound (~40 s, mostly waiting on Claude). 2 lets two PRs run at once while keeping concurrent LLM spend small. |
| `AVIVOPS_QUEUE_SIZE` | 20 | 1–1,000 | Waiting jobs (distinct PRs). Full → `503`, visible and re-deliverable in GitHub (D3). |
| `AVIVOPS_JOB_TIMEOUT_S` | 600 | 60–3,600 | The job's deadline (§8: "10 minutes"). |
| `AVIVOPS_DRAIN_TIMEOUT_S` | 90 | 0–600 | How long shutdown waits for running reviews. A complex review takes ~40 s; M6 must set `terminationGracePeriodSeconds` above this. |

Loaded at startup as well (M4.3), all required, all fail fast: the M2 settings, `AVIVOPS_GITHUB_APP_CLIENT_ID`, `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH` (the key file is parsed), and `ANTHROPIC_API_KEY` (presence only, like the CLI; the Anthropic SDK reads it from the environment, the service never holds it).

## Decisions to approve

1. **Failure notices don't count as "already reviewed".** D4 uses our comment's marker to skip a commit that was already reviewed (useful on `reopened`, on a manual redelivery, after a restart). But a failure notice carries the same marker, so a fixed Anthropic key would never get the commit re-reviewed without a new push. Proposal: the failure notice's marker gets `state=failed` (`<!-- avivops:review v1 sha=… state=failed -->`), and `parse_marker` reports it. A small, additive renderer change; no comment has been posted in the old format yet (M3's dry-run writes nothing).
2. **Author check:** a comment is ours only when `performed_via_github_app.client_id` equals `AVIVOPS_GITHUB_APP_CLIENT_ID` **and** its body starts with our marker. Anyone can type the marker; only our App can be its author. If there are several, the oldest is updated and a WARNING notes the extras. I'll confirm in M4.4 that GitHub fills `performed_via_github_app` on comments our installation token creates; if it doesn't, I stop and report before changing the check.
3. **The job timeout is cooperative.** Python can't stop a thread, so the deadline is checked at step boundaries (before each GitHub phase, before the engine, before posting). A running engine call is **not** interrupted; it's bounded by the Anthropic SDK's own timeouts and retries (engine config: 3 retries). Real isolation (a subprocess, or a separate worker Deployment) is the Phase 2 durable-queue work. *Alternative considered:* run the engine in an inner thread and abandon it on timeout: frees the worker, but leaves orphaned threads still calling Claude, with nothing bounding how many pile up. Not worth it now.
4. **Superseded jobs stop early.** When a push arrives while the same PR's job is running, the running job is flagged and checks the flag before the engine (saves the LLM cost) and before posting. A job already inside the engine finishes, then skips posting; the newer job posts. So "rapid double push → one review for the latest SHA" holds for the comment, and costs at most one extra LLM run.
5. **Errors are logged without their message.** Exception messages can quote PR content (a Pydantic error repeats its input, an engine error may quote a diff). Job failures log `error_type` (the class name), the stack frames (file, line, function) and our job ID, never `str(exc)`. GitHub errors (M3) keep their safe message (method, path, status, request ID).
6. **Cost and route are not logged in M4 (deviation from D11, to approve).** D11 lists `route` and `llm_cost_usd`, but the engine's output (`GraphOutput`) exposes only `output`, `degraded` and `fallback`; cost and route exist only as text lines in the reasoning trace. Options: (a) **defer** to M10 and read cost in the Anthropic Console meanwhile *(recommended: keeps M4 off the engine)*; (b) add `route` and `usage_cost_usd` to `GraphOutput` now: a small additive engine change, with a PLAN.md update and tests. Parsing the trace text is not an option (brittle).
7. **Jev and Langfuse in the service.** The service calls `build_graph().invoke` without `traced_run`, so Langfuse is never used, whatever the environment holds. Jev is read from `JEV_API_KEY` by the engine; per D13 it must be empty for the service. The service logs a startup WARNING if it's set (not a hard failure, because your local `.env` may hold it for the CLI). For M4.4, leave it empty.
8. **No new dependencies.** Threads from the standard library; everything else exists.

## Logging (fields added to `LOG_FIELDS`)
`risk_level`, `degraded` (stage names), `fallback`, `comment_id`, `replaced_job_id` (coalescing), `queued`, `running`, `error_type`, `stack` (frames only), `timeout_s`. One summary line per job; one line per coalesce, drop and drain. Still never: tokens, the JWT, the key, the webhook secret, PR titles, bodies, diffs or file contents, the rendered comment.

## External items you must finish before the local E2E (M4.4)
None of them is needed for M4.1–M4.3 (all offline), so you can do them while I code.

| # | Item | Notes |
|---|---|---|
| **G3** | Create a smee.io channel (https://smee.io → "Start a new channel") | Treat the URL as semi-secret: anyone with it can read your deliveries. |
| **G4b** | In the App's settings: **Webhook Active ✔**, **Webhook URL = the smee URL**, **Webhook secret = the same value as `AVIVOPS_WEBHOOK_SECRET`** in `.env` (G2) | Check the App is subscribed to the **Pull request** event (G4c). |
| **G11** | `AVIVOPS_ALLOWED_ACCOUNT_IDS` in `.env` holds your account ID (`gh api users/avivamidor1 --jq .id`), plus your partner's if you want | Deny by default: without it, every delivery is `ignored: account_not_allowed`. |
| **Anthropic** | `ANTHROPIC_API_KEY` in `.env` (your dev key is fine for M4; the separate production key is for M6). A spend limit in the Anthropic Console is recommended. | The E2E costs a few cents (tiny PR → simple path). |
| **Jev** | `JEV_API_KEY` empty in `.env` (or comment it out) | D13. |
| **Node.js** | `node --version` works, for `npx smee-client` | Only the smee client needs it. |
| **G1** | The test repository `avivamidor1/avivops-sandbox` with the App installed (done in M3) | I'll prepare the tiny PR branches with `gh` when we get there, with your OK. |

When ready, tell me "ready". Never paste the secret, the key or the smee URL into the chat: the service reads them from `.env`, and you can start the smee client yourself.

## Acceptance criteria
1. **Opened** → exactly one AvivOps comment, with the head SHA in its marker. *(integration test + E2E)*
2. **Push** → the **same** comment updated, with the new SHA. *(integration test + E2E)*
3. **Rapid double push** → one comment, for the latest SHA; a waiting job is replaced, not run. *(unit + integration test + E2E)*
4. **Invalid Anthropic key** → the failure notice, with the job ID as reference, and an ERROR log line without the error text. *(integration test + E2E, free)*
5. A look-alike marker comment by another author is never edited; ours is found by client ID + marker. *(test; author field confirmed in E2E)*
6. Closed, draft or moved-on PRs are skipped without a comment; an already-reviewed commit isn't reviewed twice; a failure notice doesn't block a retry. *(tests)*
7. Queue: bounded (full → `503`), coalescing, one job per PR at a time, a crashing handler doesn't kill its worker, shutdown drops waiting jobs and waits for running ones up to the drain timeout. *(unit tests, deterministic, no real sleeps)*
8. Startup fails, naming the variable only, when an App setting or `ANTHROPIC_API_KEY` is missing or the key file is wrong. *(tests)*
9. No log record contains a token, the JWT, the private key, the webhook secret or PR text. *(log-capture tests)*
10. `uv run pytest` passes (537 existing + new), with **no paid calls and no network**; `uv run ruff check src/avivops tests/avivops` is clean.

## How we'll verify
- **Automated, offline:** fake GitHub (`httpx.MockTransport`, the recorded M1.4 PRs), a fake engine returning canned `GraphOutput`s or raising, the real `WorkerQueue` driven through the real app with `TestClient`. Threads are synchronised with events and a test-only "wait until idle", never with `sleep`.
- **Manual, local (M4.4):** the runs listed above, a few cents of Claude usage. I'll put links to the resulting comment, the JSON log lines (metadata only) and the timings in the PR description.

## Out of scope for M4 (later milestones)
Docker (M5) · readiness probe and `terminationGracePeriodSeconds` (M6, the drain timeout is ready for it) · public HTTPS and the production webhook URL (M7) · cost/route in the logs (decision 6) · a durable queue, retries of failed jobs, multiple replicas (Phase 2) · install page (`GET /`, `GET /github/setup`) · Check Runs or inline comments.

## Risks
- **Engine thread-safety with 2 workers.** The engine was built for one CLI run per process. M1.1 removed the per-process context cache; in M4.2 I'll check the remaining module-level state (caches, the LangChain clients) and add a test that runs two fake-LLM reviews concurrently. If something isn't safe, the fallback is `AVIVOPS_WORKERS=1`.
- **`performed_via_github_app` on our own comments** (decision 2): to be confirmed live in M4.4.
- **Lost reviews on restart** (D3 limitation, accepted): waiting jobs are dropped at shutdown; the next push or a manual redelivery retries.
- **smee.io is a third-party relay** that sees your test repository's deliveries during development; it's never used in production (M7 switches to the real URL).


---

## Implementation notes (M4.1–M4.3 — 2026-12-14)

What was built differs from, or adds to, the plan above in these details:

- **`WorkerQueue`** (M4.1, `queue.py`): waiting jobs are keyed by (repository ID, PR number) in an ordered map, so a replacement keeps the old job's place in line. A running job is flagged as superseded only when the newer job has a **different** head SHA (a redelivery of the same commit doesn't cancel it; the later job then finds `already_reviewed`). Workers are daemon threads named `avivops-worker-N`. `submit` wakes all waiters (`notify_all`), because a single `notify` could wake a thread that can't take the job. `wait_until_idle(timeout)` exists for tests. A crashing job is logged as `job crashed` and the worker carries on (the broad `except` is marked `noqa: BLE001`).
- **Settings:** `AVIVOPS_WORKERS` 1–8 (2), `AVIVOPS_QUEUE_SIZE` 1–1,000 (20), `AVIVOPS_JOB_TIMEOUT_S` 60–3,600 (600), `AVIVOPS_DRAIN_TIMEOUT_S` 0–600 (90). An out-of-range value names the variable and its range (bounds aren't secret).
- **`error_fields(exc)`** in `logging.py`: `error_type` + `stack` (up to 30 innermost frames as `file:line in function`), never the message and never `exc_info`. New log fields: `replaced_job_id`, `queued`, `running`, `workers`, `dropped`, `error_type`, `stack`, `comment_id`, `risk_level`, `degraded`.
- **`ReviewRunner`** (M4.2, `review_job.py`): the outcomes are `full`, `degraded`, `fallback`, `skipped` (`pr_closed`, `draft`, `stale`, `repository_mismatch`, `already_reviewed`, `superseded`, `not_found`), `fatal`, `github_error`, `adapter_error`, `timeout`; one `review job finished` line per job. The repository check uses the base repository's **ID** (names can change). `fetch_context` moved here from the dry-run, which now imports it.
- **Marker** (decision 1): a failure notice starts with `<!-- avivops:review v1 sha=… state=failed -->`; `parse_marker` returns `Marker(sha, failed)`.
- **Engine thread-safety** (risk): the engine keeps no per-review state between runs (the risk agent's tools get their data through `ToolRuntime`; the one `@cache` is a pure glob → regex helper). `tests/test_pipeline.py` holds six reviews on one compiled graph at a barrier and checks each keeps its own PR and context. So `AVIVOPS_WORKERS=2` stays the default.
- **Service wiring** (M4.3, `app.py`): `create_app(settings, queue, *, app_settings, engine, transport, env)`. With a `queue` injected (M2's `RecordingJobQueue`), no pipeline is built, which is what the M2 receiver tests now do. Otherwise startup needs the App settings and `ANTHROPIC_API_KEY`; the graph is built once and `build_graph().invoke` is the engine. Shutdown runs the drain with `asyncio.to_thread`, then closes the HTTP client. A `JEV_API_KEY` in the environment is a startup warning.
- **Running it locally:** `uv run --env-file .env uvicorn avivops.app:app --port 8000`. If your `.env` holds `JEV_API_KEY` for the CLI, start it without that variable (D13); M4.4 did so with a short `python -c` wrapper that loads `.env` and removes it.
- **Tests:** 626 pass (89 new in M4), all offline: the queue (events, no sleeps), the job against a fake GitHub and a fake engine, and the real app + queue + job (`test_service_flow.py`). Lint: `ruff check src/avivops tests/avivops` is clean.

### Known limitations (carried forward)
- **The job deadline is cooperative** (decision 3): a running engine call isn't interrupted; it's bounded by the Anthropic SDK's own timeouts and retries.
- **Waiting jobs are lost on restart** (D3); the next push or a manual redelivery retries.
- **A review whose comment fails to post is lost** (§8); the next push retries.
- **Cost and route are not logged** (decision 6, deferred to M10).
- The drain timeout (90 s) needs `terminationGracePeriodSeconds` above it in M6.

---

## Local E2E results (M4.4 — 2026-12-14)

Service: `uvicorn` on `127.0.0.1:8010` (port 8000 was taken by another local process), started with `.env` loaded and `JEV_API_KEY` removed from its environment (D13); 2 workers; webhooks forwarded by `smee-client` to `/webhooks/github`. Test PR: [avivamidor1/avivops-sandbox#2](https://github.com/avivamidor1/avivops-sandbox/pull/2), a one-file docs change (`docs/e2e-note.md`), branch `m4-e2e`.

| Step | What happened | Result |
|---|---|---|
| e (happened first) | PR opened while `.env` held a key Anthropic rejects (`401 authentication_error`, confirmed with a free models call) | `fatal` → failure notice with `state=failed` marker and job reference; log: `error_type: AnthropicAuthenticationError` + frames, no message ✅ |
| a | Key fixed, service restarted; PR closed + reopened (same commit) | the failed commit was retried: `full`, risk low, 11.1 s; the **same** comment updated ✅ |
| b | One push | `full`, 7.6 s; same comment, marker = new SHA ✅ |
| c | Two pushes ~2 s apart | the first job was flagged superseded and stopped **before the engine** (2.4 s, no LLM cost); the second reviewed (7.5 s); still one comment, latest SHA ✅ |
| d | Close + reopen (same commit) | `closed` ignored; `reopened` → `skipped: already_reviewed`, 1.0 s, no LLM call ✅ |
| f | PR closed | `ignored: unsupported_action`; service stopped with `dropped: 0` ✅ |

- **Decision 2 confirmed:** GitHub fills `performed_via_github_app.client_id` on comments created with our installation token; it equals `AVIVOPS_GITHUB_APP_CLIENT_ID`. Author: `avivops-review-bot[bot]` (type Bot).
- **Cost:** three engine runs on the simple path; the trace reports ~$0.008 for one (Opus 5.5, prompt cache hit).
- **Context:** the comment's provenance reads "AGENTS.md, file tree, README.md. No core paths are defined" (from the base commit).
- **Logs:** both service logs searched for the PR title, file text, `ghs_`/`ghu_` tokens, `BEGIN RSA`, `sk-ant` and `Bearer`: no matches.
- **Recorded fixture:** the real `opened` delivery, fetched from the App's delivery log, trimmed into `tests/avivops/fixtures/webhooks/pull_request.opened.recorded.json`; `classify` tests run on it (closes M2's hand-built-fixtures limitation).

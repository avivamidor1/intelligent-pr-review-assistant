"""The AvivOps web service (M2, M4): `uv run uvicorn avivops.app:app`.

Locally: `uv run --env-file .env uvicorn avivops.app:app --port 8000`.

Design: docs/avivops/phase-1/02-architecture.md (D1, D3, §8), 06-m2-plan.md and 08-m4-plan.md.

Settings are loaded in the lifespan, not at import: importing this module never needs
environment variables, and a bad configuration still stops the process at startup, because
Uvicorn exits when the lifespan's startup fails. Tests pass their own `Settings` to
`create_app`, so they never depend on the developer's shell.

Startup (M4.3), all fail fast: the service settings, the GitHub App settings (client ID and
the parsed private key) and `ANTHROPIC_API_KEY` (presence only; the Anthropic SDK reads it).
In GKE the key arrives as a file instead, named by `ANTHROPIC_API_KEY_FILE` (M6.1): it's read
at startup and placed in this process's environment (in memory only), where the SDK finds it,
so the engine is unchanged and the key never appears in the pod spec.
It then builds what every review shares: one HTTP client for GitHub, one installation-token
cache, the compiled review graph, the `ReviewRunner` and the `WorkerQueue` (D3). Shutdown
drains the queue (running reviews get up to `AVIVOPS_DRAIN_TIMEOUT_S`), then closes the
HTTP client. Langfuse is never used here (`traced_run` isn't called), and Jev must be off
(D13): a `JEV_API_KEY` in the environment only earns a warning, since a local `.env` may
hold it for the CLI.

Tests inject a queue (M2's `RecordingJobQueue`: no pipeline is built), or App settings, an
engine and an HTTP transport (the real queue and job, with fakes at the edges).

`POST /webhooks/github` (06-m2-plan.md, "Request flow"): size → signature → headers/JSON →
dedupe → filter and allowlist → queue. The delivery ID is claimed before the filter, so a
repeated delivery is answered "duplicate" whatever it is, and released again only on 503.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from agent_workflow.graph import build_graph
from avivops.github_auth import InstallationTokenProvider
from avivops.github_http import new_http_client
from avivops.logging import configure_logging, get_logger
from avivops.queue import DeliveryDedupe, JobQueue, QueueFull, ReviewJob, WorkerQueue
from avivops.review_job import Engine, ReviewRunner
from avivops.settings import (
    FILE_SUFFIX,
    GitHubAppSettings,
    Settings,
    SettingsError,
    load_github_app_settings,
    load_settings,
    log_level_number,
    secret_from_env,
)
from avivops.webhooks import WebhookRejected, classify, delivery_id_for_log, receive

log = get_logger("app")

ANTHROPIC_KEY_VAR = "ANTHROPIC_API_KEY"
JEV_KEY_VAR = "JEV_API_KEY"


def _real_engine(env: Mapping[str, str]) -> Engine:
    """The compiled review graph, built once and shared by the workers (one review per
    `invoke`; tested for concurrent use in tests/test_pipeline.py).

    A key read from `ANTHROPIC_API_KEY_FILE` is written to `os.environ` (whatever `env` is),
    because that's where the Anthropic SDK looks; the file is authoritative."""
    key = secret_from_env(env, ANTHROPIC_KEY_VAR)
    if key is None or not key.strip():
        raise SettingsError(
            f"missing required environment variable(s): {ANTHROPIC_KEY_VAR} "
            f"(or {ANTHROPIC_KEY_VAR}{FILE_SUFFIX})"
        )
    if env.get(ANTHROPIC_KEY_VAR + FILE_SUFFIX, "").strip():
        os.environ[ANTHROPIC_KEY_VAR] = key
    if env.get(JEV_KEY_VAR, "").strip():
        log.warning(
            "JEV_API_KEY is set: uncertain PRs will be sent to Jev. The service should run "
            "without it (architecture D13)"
        )
    return build_graph().invoke


def create_app(
    settings: Settings | None = None,
    queue: JobQueue | None = None,
    *,
    app_settings: GitHubAppSettings | None = None,
    engine: Engine | None = None,
    transport: httpx.BaseTransport | None = None,
    env: Mapping[str, str] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        environ = os.environ if env is None else env
        loaded = settings if settings is not None else load_settings(environ)
        configure_logging(log_level_number(loaded))
        app.state.settings = loaded
        app.state.dedupe = DeliveryDedupe(loaded.dedupe_size)

        http: httpx.Client | None = None
        workers: WorkerQueue | None = None
        if queue is not None:
            app.state.queue = queue
        else:
            github_app = app_settings if app_settings is not None else load_github_app_settings(environ)
            review_engine = engine if engine is not None else _real_engine(environ)
            http = new_http_client(transport)
            runner = ReviewRunner(
                http,
                InstallationTokenProvider(github_app, http),
                app_client_id=github_app.client_id,
                engine=review_engine,
                job_timeout_s=loaded.job_timeout_s,
            )
            workers = WorkerQueue(
                runner,
                workers=loaded.workers,
                max_waiting=loaded.queue_size,
                drain_timeout_s=loaded.drain_timeout_s,
            )
            workers.start()
            app.state.queue = workers

        count = len(loaded.allowed_account_ids)
        if count:
            log.info("service starting", extra={"allowed_accounts": count})
        else:
            log.warning(
                "service starting with an empty account allowlist: no pull request will be "
                "reviewed",
                extra={"allowed_accounts": 0},
            )
        try:
            yield
        finally:
            log.info("service stopping")
            if workers is not None:
                # Blocks up to the drain timeout: run it off the event loop.
                await asyncio.to_thread(workers.shutdown)
            if http is not None:
                http.close()

    app = FastAPI(
        title="AvivOps",
        lifespan=lifespan,
        # No public API docs: the service has two machine-facing endpoints.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/webhooks/github")
    async def github_webhook(request: Request) -> JSONResponse:
        settings: Settings = request.app.state.settings
        try:
            delivery = await receive(
                request,
                secret=settings.webhook_secret.get_secret_value().encode(),
                max_bytes=settings.max_body_bytes,
            )
        except WebhookRejected as rejected:
            log.warning(
                "webhook rejected",
                extra={
                    "delivery_id": delivery_id_for_log(request),
                    "status": rejected.status_code,
                    "reason": rejected.reason,
                },
            )
            return JSONResponse(
                {"status": "rejected", "reason": rejected.reason},
                status_code=rejected.status_code,
            )
        dedupe: DeliveryDedupe = request.app.state.dedupe
        if not dedupe.claim(delivery.delivery_id):
            log.info(
                "webhook duplicate",
                extra={
                    "delivery_id": delivery.delivery_id,
                    "event": delivery.event,
                    "outcome": "duplicate",
                    "status": 200,
                },
            )
            return JSONResponse({"status": "duplicate"}, status_code=200)

        decision = classify(delivery, settings.allowed_account_ids)
        extra = {"delivery_id": delivery.delivery_id, "event": delivery.event} | decision.log

        if decision.kind == "log_only":
            log.info("webhook logged", extra=extra | {"outcome": "logged", "status": 200})
            return JSONResponse({"status": "logged"}, status_code=200)
        if decision.kind == "ignored":
            log.info(
                "webhook ignored",
                extra=extra | {"outcome": "ignored", "reason": decision.reason, "status": 200},
            )
            return JSONResponse({"status": "ignored", "reason": decision.reason}, status_code=200)

        assert decision.target is not None
        job = ReviewJob.create(delivery.delivery_id, decision.target)
        job_queue: JobQueue = request.app.state.queue
        try:
            job_queue.submit(job)
        except QueueFull:
            # Not recorded as handled: a redelivery with the same ID must be accepted.
            dedupe.release(delivery.delivery_id)
            log.warning(
                "webhook rejected: queue full",
                extra=extra | {"outcome": "rejected", "reason": "queue_full", "status": 503},
            )
            return JSONResponse({"status": "rejected", "reason": "queue_full"}, status_code=503)

        log.info(
            "webhook queued",
            extra=extra | {"job_id": job.job_id, "outcome": "queued", "status": 202},
        )
        return JSONResponse({"status": "queued", "job_id": job.job_id}, status_code=202)

    return app


app = create_app()

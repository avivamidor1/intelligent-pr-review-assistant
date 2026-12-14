"""The AvivOps web service (M2): `uv run uvicorn avivops.app:app`.

Design: docs/avivops/phase-1/02-architecture.md (D1, §8) and 06-m2-plan.md.

Settings are loaded in the lifespan, not at import: importing this module never needs
environment variables, and a bad configuration still stops the process at startup, because
Uvicorn exits when the lifespan's startup fails. Tests pass their own `Settings` to
`create_app`, so they never depend on the developer's shell.

`POST /webhooks/github` (06-m2-plan.md, "Request flow"): size → signature → headers/JSON →
dedupe → filter and allowlist → queue. The delivery ID is claimed before the filter, so a
repeated delivery is answered "duplicate" whatever it is, and released again only on 503.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from avivops.logging import configure_logging, get_logger
from avivops.queue import (
    DeliveryDedupe,
    JobQueue,
    QueueFull,
    RecordingJobQueue,
    ReviewJob,
)
from avivops.settings import Settings, load_settings, log_level_number
from avivops.webhooks import WebhookRejected, classify, delivery_id_for_log, receive

log = get_logger("app")


def create_app(settings: Settings | None = None, queue: JobQueue | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        loaded = settings if settings is not None else load_settings()
        configure_logging(log_level_number(loaded))
        app.state.settings = loaded
        app.state.dedupe = DeliveryDedupe(loaded.dedupe_size)
        # M4 replaces the recording stub with the worker queue (architecture D3).
        app.state.queue = queue if queue is not None else RecordingJobQueue()
        count = len(loaded.allowed_account_ids)
        if count:
            log.info("service starting", extra={"allowed_accounts": count})
        else:
            log.warning(
                "service starting with an empty account allowlist: no pull request will be "
                "reviewed",
                extra={"allowed_accounts": 0},
            )
        yield
        log.info("service stopping")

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

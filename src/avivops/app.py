"""The AvivOps web service (M2.1): `uv run uvicorn avivops.app:app`.

Design: docs/avivops/phase-1/02-architecture.md (D1, §8) and 06-m2-plan.md.

Settings are loaded in the lifespan, not at import: importing this module never needs
environment variables, and a bad configuration still stops the process at startup, because
Uvicorn exits when the lifespan's startup fails. Tests pass their own `Settings` to
`create_app`, so they never depend on the developer's shell.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from avivops.logging import configure_logging, get_logger
from avivops.settings import Settings, load_settings, log_level_number
from avivops.webhooks import WebhookRejected, classify, delivery_id_for_log, receive

log = get_logger("app")


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        loaded = settings if settings is not None else load_settings()
        configure_logging(log_level_number(loaded))
        app.state.settings = loaded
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

        # M2.4 adds the dedupe and the queue.
        log.info("webhook accepted", extra=extra | {"outcome": "accepted", "status": 202})
        return JSONResponse({"status": "accepted"}, status_code=202)

    return app


app = create_app()

"""GitHub webhook checks (M2.2): body size, signature, headers, JSON.

Design: docs/avivops/phase-1/06-m2-plan.md ("Request flow") and 02-architecture.md §7.

Order matters: the size limit comes first (so a huge body is never held in memory), then the
signature over the raw bytes (so unauthenticated input never reaches the JSON parser or the
logs), then the headers and the JSON. Each check raises `WebhookRejected` with the HTTP status
and a short machine-readable reason; the route turns it into the response.

The signature is GitHub's `X-Hub-Signature-256: sha256=<hex HMAC-SHA256 of the raw body>`,
compared in constant time. The older SHA-1 header `X-Hub-Signature` is never accepted.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from typing import Any

from starlette.requests import Request

SIGNATURE_HEADER = "X-Hub-Signature-256"
EVENT_HEADER = "X-GitHub-Event"
DELIVERY_HEADER = "X-GitHub-Delivery"

_SIGNATURE_RE = re.compile(r"sha256=([0-9a-fA-F]{64})")
# GitHub's event names and delivery GUIDs are short and plain. Anything else is a bad request,
# and is never echoed into the logs.
_HEADER_VALUE_RE = re.compile(r"[A-Za-z0-9_.\-]{1,100}")


class WebhookRejected(Exception):
    """A request that fails a check. `reason` is safe to log and to return."""

    def __init__(self, status_code: int, reason: str) -> None:
        super().__init__(reason)
        self.status_code = status_code
        self.reason = reason


@dataclass(frozen=True)
class Delivery:
    """A verified webhook delivery."""

    event: str
    delivery_id: str
    payload: dict[str, Any]


def delivery_id_for_log(request: Request) -> str | None:
    """The delivery header if it looks like one, for log lines about rejected requests."""
    value = request.headers.get(DELIVERY_HEADER)
    return value if value and _HEADER_VALUE_RE.fullmatch(value) else None


async def read_body_limited(request: Request, max_bytes: int) -> bytes:
    """The raw body, or 413 once it passes `max_bytes`, whatever `Content-Length` claims."""
    declared = request.headers.get("content-length")
    if declared is not None:
        if not declared.isdigit():
            raise WebhookRejected(400, "bad_content_length")
        if int(declared) > max_bytes:
            raise WebhookRejected(413, "body_too_large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > max_bytes:
            raise WebhookRejected(413, "body_too_large")
        chunks.append(chunk)
    return b"".join(chunks)


def verify_signature(secret: bytes, body: bytes, header: str | None) -> None:
    """Raise 401 unless `header` is a valid `sha256=` HMAC of `body` with `secret`."""
    if not header:
        raise WebhookRejected(401, "missing_signature")
    match = _SIGNATURE_RE.fullmatch(header.strip())
    if match is None:
        raise WebhookRejected(401, "malformed_signature")
    expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, match.group(1).lower()):
        raise WebhookRejected(401, "bad_signature")


def parse_delivery(headers: Any, body: bytes) -> Delivery:
    """Headers and JSON of a verified request → `Delivery`, or 400."""
    event = headers.get(EVENT_HEADER)
    if not event or not _HEADER_VALUE_RE.fullmatch(event):
        raise WebhookRejected(400, "missing_event_header")
    delivery_id = headers.get(DELIVERY_HEADER)
    if not delivery_id or not _HEADER_VALUE_RE.fullmatch(delivery_id):
        raise WebhookRejected(400, "missing_delivery_header")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise WebhookRejected(400, "invalid_json") from None
    if not isinstance(payload, dict):
        raise WebhookRejected(400, "invalid_json")
    return Delivery(event=event, delivery_id=delivery_id, payload=payload)


async def receive(request: Request, *, secret: bytes, max_bytes: int) -> Delivery:
    """Every check, in order: size → signature → headers → JSON."""
    body = await read_body_limited(request, max_bytes)
    verify_signature(secret, body, request.headers.get(SIGNATURE_HEADER))
    return parse_delivery(request.headers, body)

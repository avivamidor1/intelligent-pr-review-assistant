"""GitHub webhook checks (M2.2) and the event filter with the account allowlist (M2.3).

Design: docs/avivops/phase-1/06-m2-plan.md ("Request flow") and 02-architecture.md §7.

Order matters: the size limit comes first (so a huge body is never held in memory), then the
signature over the raw bytes (so unauthenticated input never reaches the JSON parser or the
logs), then the headers and the JSON. Each check raises `WebhookRejected` with the HTTP status
and a short machine-readable reason; the route turns it into the response.

The signature is GitHub's `X-Hub-Signature-256: sha256=<hex HMAC-SHA256 of the raw body>`,
compared in constant time. The older SHA-1 header `X-Hub-Signature` is never accepted.

`classify` (M2.3) then decides what a verified delivery is for: a review, a log line only,
or nothing. The allowlist is on `repository.owner.id`, the numeric ID of the account that
owns the repository: it never changes, unlike a login, and it's the account that installed
the App there (architecture D2). It is deny by default: an empty list reviews nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError
from starlette.requests import Request

SIGNATURE_HEADER = "X-Hub-Signature-256"
EVENT_HEADER = "X-GitHub-Event"
DELIVERY_HEADER = "X-GitHub-Delivery"

_SIGNATURE_RE = re.compile(r"sha256=([0-9a-fA-F]{64})")
# GitHub's event names and delivery GUIDs are short and plain. Anything else is a bad request,
# and is never echoed into the logs.
_HEADER_VALUE_RE = re.compile(r"[A-Za-z0-9_.\-]{1,100}")

# Pull request actions that call for a (new) review. Draft PRs wait for `ready_for_review`
# (README assumption 3). Everything else (closed, edited, labeled, assigned…) is ignored.
REVIEW_ACTIONS = frozenset({"opened", "synchronize", "reopened", "ready_for_review"})
# Events that are logged and answered, never acted on. `installation*` lines carry the account
# ID, which is how you learn the IDs to put in the allowlist.
LOG_ONLY_EVENTS = frozenset({"ping", "installation", "installation_repositories"})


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


# --- event filter (M2.3) -------------------------------------------------------------------


class _Model(BaseModel):
    # Only the fields we read; GitHub sends many more, and adds new ones over time. Strict:
    # GitHub sends real JSON types, so "55501" for an ID or "yes" for a flag is malformed.
    model_config = ConfigDict(extra="ignore", frozen=True, strict=True)


class _Id(_Model):
    id: PositiveInt


class _Head(_Model):
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")


class _PullRequest(_Model):
    number: PositiveInt
    state: str
    draft: bool = False
    head: _Head


class _Repository(_Model):
    id: PositiveInt
    full_name: str = Field(min_length=3, max_length=200, pattern=r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$")
    owner: _Id


class _PullRequestEvent(_Model):
    action: str
    installation: _Id
    repository: _Repository
    pull_request: _PullRequest


@dataclass(frozen=True)
class ReviewTarget:
    """What a review job needs to know. IDs and numbers only: no PR content."""

    installation_id: int
    repo_id: int
    repo_full_name: str
    owner_id: int
    pr_number: int
    head_sha: str
    action: str


@dataclass(frozen=True)
class Decision:
    kind: Literal["review", "log_only", "ignored"]
    reason: str | None = None
    target: ReviewTarget | None = None
    # Metadata for the log line; never content.
    log: dict[str, Any] = field(default_factory=dict)


def _int_at(payload: dict[str, Any], *path: str) -> int | None:
    value: Any = payload
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _short_str(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) and _HEADER_VALUE_RE.fullmatch(value) else None


def _log_only(delivery: Delivery, allowed_ids: AbstractSet[int]) -> Decision:
    payload = delivery.payload
    account_id = _int_at(payload, "installation", "account", "id")
    log: dict[str, Any] = {
        "action": _short_str(payload, "action"),
        "installation_id": _int_at(payload, "installation", "id"),
        "account_id": account_id,
    }
    if account_id is not None:
        log["allowed"] = account_id in allowed_ids
    return Decision("log_only", log=log)


def classify(delivery: Delivery, allowed_ids: AbstractSet[int]) -> Decision:
    """A verified delivery → review / log only / ignored (with a reason). Pure."""
    if delivery.event in LOG_ONLY_EVENTS:
        return _log_only(delivery, allowed_ids)
    if delivery.event != "pull_request":
        return Decision("ignored", "unsupported_event")

    action = _short_str(delivery.payload, "action")
    if action not in REVIEW_ACTIONS:
        return Decision("ignored", "unsupported_action", log={"action": action})

    try:
        event = _PullRequestEvent.model_validate(delivery.payload)
    except ValidationError as exc:
        # Name the fields, never the values: they come from the payload.
        fields = sorted({".".join(str(p) for p in err["loc"]) for err in exc.errors()})
        return Decision(
            "ignored", "malformed_payload", log={"action": action, "fields": fields[:5]}
        )

    repo, pr = event.repository, event.pull_request
    log = {
        "action": action,
        "installation_id": event.installation.id,
        "account_id": repo.owner.id,
        "repo": repo.full_name,
        "pr": pr.number,
        "head_sha": pr.head.sha,
    }
    if repo.owner.id not in allowed_ids:
        return Decision("ignored", "account_not_allowed", log=log | {"allowed": False})
    if pr.state != "open":
        return Decision("ignored", "pr_not_open", log=log)
    if pr.draft:
        return Decision("ignored", "draft", log=log)

    target = ReviewTarget(
        installation_id=event.installation.id,
        repo_id=repo.id,
        repo_full_name=repo.full_name,
        owner_id=repo.owner.id,
        pr_number=pr.number,
        head_sha=pr.head.sha,
        action=action,
    )
    return Decision("review", target=target, log=log)


async def receive(request: Request, *, secret: bytes, max_bytes: int) -> Delivery:
    """Every check, in order: size → signature → headers → JSON."""
    body = await read_body_limited(request, max_bytes)
    verify_signature(secret, body, request.headers.get(SIGNATURE_HEADER))
    return parse_delivery(request.headers, body)

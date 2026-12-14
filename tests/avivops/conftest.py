"""Shared helpers for the AvivOps service tests: a test secret and signed webhook requests."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from typing import Any

import pytest

TEST_SECRET = "test-webhook-secret-0123456789"


def signature(body: bytes, secret: str = TEST_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def webhook_headers(
    body: bytes,
    *,
    event: str = "pull_request",
    delivery_id: str = "11111111-2222-3333-4444-555555555555",
    secret: str = TEST_SECRET,
) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": delivery_id,
        "X-Hub-Signature-256": signature(body, secret),
    }


SignedRequest = Callable[..., tuple[bytes, dict[str, str]]]


@pytest.fixture
def signed() -> SignedRequest:
    """`signed(payload, **header_options) -> (body, headers)`, signed with the test secret."""

    def build(payload: Any, **options: str) -> tuple[bytes, dict[str, str]]:
        body = json.dumps(payload).encode()
        return body, webhook_headers(body, **options)

    return build

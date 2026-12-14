"""Delivery dedupe and the review job queue seam (M2.4).

Design: docs/avivops/phase-1/02-architecture.md (D3, D4) and 06-m2-plan.md.

- `DeliveryDedupe` remembers recent `X-GitHub-Delivery` IDs in a bounded LRU, so a delivery
  GitHub sends twice is reviewed once. It lives in memory, which is why Phase 1 runs exactly
  one replica (D3). A claim is taken back when the job can't be queued (503), because GitHub
  keeps the same delivery ID on a manual redelivery.
- `JobQueue` is the seam the receiver depends on. M2 ships `RecordingJobQueue`, which only
  keeps the jobs; M4 replaces it with the bounded queue and worker threads of D3, and a
  durable queue could replace that later without touching the receiver.
"""

from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from avivops.webhooks import ReviewTarget


class QueueFull(Exception):
    """The queue can't take another job right now. The receiver answers 503."""


@dataclass(frozen=True)
class ReviewJob:
    """One review to run. IDs and numbers only: the worker fetches the PR itself (M3/M4)."""

    job_id: str
    delivery_id: str
    received_at: datetime
    installation_id: int
    repo_id: int
    repo_full_name: str
    owner_id: int
    pr_number: int
    head_sha: str
    action: str

    @classmethod
    def create(cls, delivery_id: str, target: ReviewTarget) -> ReviewJob:
        return cls(
            job_id=uuid.uuid4().hex,
            delivery_id=delivery_id,
            received_at=datetime.now(UTC),
            installation_id=target.installation_id,
            repo_id=target.repo_id,
            repo_full_name=target.repo_full_name,
            owner_id=target.owner_id,
            pr_number=target.pr_number,
            head_sha=target.head_sha,
            action=target.action,
        )


class JobQueue(Protocol):
    def submit(self, job: ReviewJob) -> None:
        """Accept the job, or raise `QueueFull`. Must return quickly: it runs in the request."""
        ...


class RecordingJobQueue:
    """M2's stand-in: keeps submitted jobs, bounded so a long-running M2 can't grow forever."""

    def __init__(self, max_size: int = 1_000) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        self.max_size = max_size
        self._jobs: list[ReviewJob] = []
        self._lock = threading.Lock()

    def submit(self, job: ReviewJob) -> None:
        with self._lock:
            if len(self._jobs) >= self.max_size:
                raise QueueFull
            self._jobs.append(job)

    @property
    def jobs(self) -> list[ReviewJob]:
        with self._lock:
            return list(self._jobs)


class DeliveryDedupe:
    """Bounded, thread-safe memory of recent delivery IDs (oldest forgotten first)."""

    def __init__(self, max_size: int) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        self.max_size = max_size
        self._ids: OrderedDict[str, None] = OrderedDict()
        self._lock = threading.Lock()

    def claim(self, delivery_id: str) -> bool:
        """Record the ID and return True, or return False if it was already recorded."""
        with self._lock:
            if delivery_id in self._ids:
                self._ids.move_to_end(delivery_id)
                return False
            self._ids[delivery_id] = None
            if len(self._ids) > self.max_size:
                self._ids.popitem(last=False)
            return True

    def release(self, delivery_id: str) -> None:
        """Forget a claim, so a redelivery with the same ID is handled again."""
        with self._lock:
            self._ids.pop(delivery_id, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._ids)

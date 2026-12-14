"""Delivery dedupe, the review job queue seam (M2.4) and the worker queue (M4.1).

Design: docs/avivops/phase-1/02-architecture.md (D3, D4, §8), 06-m2-plan.md and 08-m4-plan.md.

- `DeliveryDedupe` remembers recent `X-GitHub-Delivery` IDs in a bounded LRU, so a delivery
  GitHub sends twice is reviewed once. It lives in memory, which is why Phase 1 runs exactly
  one replica (D3). A claim is taken back when the job can't be queued (503), because GitHub
  keeps the same delivery ID on a manual redelivery.
- `JobQueue` is the seam the receiver depends on. M2 ships `RecordingJobQueue`, which only
  keeps the jobs; M4 replaces it with the bounded queue and worker threads of D3, and a
  durable queue could replace that later without touching the receiver.
- `WorkerQueue` (M4.1) is that bounded queue. Jobs wait per pull request: a newer job for a PR
  that is still waiting replaces the older one in place (coalescing), and only one job per PR
  runs at a time. When a job arrives for a PR whose job is running, with a new head SHA, the
  running job is told it's superseded, so it can stop before paying for the LLM and skip
  posting. Shutdown stops accepting, drops the waiting jobs (logged; the next push or a
  redelivery retries them, D3) and waits for the running ones up to the drain timeout.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from avivops.logging import error_fields, get_logger
from avivops.webhooks import ReviewTarget

log = get_logger("queue")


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


# The handler runs one job. `superseded()` turns True once a newer commit of the same PR is
# waiting; the job checks it at its step boundaries (08-m4-plan.md, decision 4).
Superseded = Callable[[], bool]
JobHandler = Callable[[ReviewJob, Superseded], object]
PullRequestKey = tuple[int, int]  # (repository ID, PR number)


def _key(job: ReviewJob) -> PullRequestKey:
    return (job.repo_id, job.pr_number)


def job_log_fields(job: ReviewJob) -> dict[str, object]:
    """The log fields that identify a job (IDs and numbers only)."""
    return {
        "job_id": job.job_id,
        "delivery_id": job.delivery_id,
        "installation_id": job.installation_id,
        "repo": job.repo_full_name,
        "pr": job.pr_number,
        "head_sha": job.head_sha,
    }


@dataclass
class _Running:
    job: ReviewJob
    superseded: threading.Event


class WorkerQueue:
    """The bounded in-process queue with worker threads (architecture D3).

    `submit` is called from the web request and never blocks on a job. `start` launches the
    workers; `shutdown` drains them. Both are called by the service's lifespan (M4.3).
    """

    def __init__(
        self,
        handler: JobHandler,
        *,
        workers: int,
        max_waiting: int,
        drain_timeout_s: float,
    ) -> None:
        if workers <= 0 or max_waiting <= 0 or drain_timeout_s < 0:
            raise ValueError("workers and max_waiting must be positive, drain_timeout_s >= 0")
        self._handler = handler
        self._workers = workers
        self.max_waiting = max_waiting
        self._drain_timeout_s = drain_timeout_s
        self._cond = threading.Condition()
        self._waiting: OrderedDict[PullRequestKey, ReviewJob] = OrderedDict()  # oldest first
        self._running: dict[PullRequestKey, _Running] = {}
        self._threads: list[threading.Thread] = []
        self._accepting = False
        self._stopping = False

    # -----------------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------------

    def start(self) -> None:
        with self._cond:
            if self._threads:
                raise RuntimeError("the queue was already started")
            self._accepting = True
            for number in range(self._workers):
                # Daemon threads: a review still running when the drain times out must not
                # keep the process alive past the platform's grace period.
                thread = threading.Thread(
                    target=self._work, name=f"avivops-worker-{number + 1}", daemon=True
                )
                self._threads.append(thread)
        for thread in self._threads:
            thread.start()
        log.info("worker queue started", extra={"workers": self._workers})

    def shutdown(self) -> bool:
        """Stop accepting, drop waiting jobs, wait for running ones up to the drain timeout.
        Returns True if every running job finished in time."""
        with self._cond:
            self._accepting = False
            self._stopping = True
            dropped = list(self._waiting.values())
            self._waiting.clear()
            self._cond.notify_all()
        for job in dropped:
            log.warning(
                "job dropped at shutdown",
                extra=job_log_fields(job) | {"outcome": "dropped", "reason": "shutdown"},
            )

        deadline = time.monotonic() + self._drain_timeout_s
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        with self._cond:
            unfinished = len(self._running)
        if unfinished:
            log.error(
                "drain timed out: running reviews are abandoned",
                extra={"running": unfinished, "dropped": len(dropped), "outcome": "drain_timeout"},
            )
        else:
            log.info("worker queue stopped", extra={"dropped": len(dropped)})
        return unfinished == 0

    # -----------------------------------------------------------------------
    # The seam (JobQueue)
    # -----------------------------------------------------------------------

    def submit(self, job: ReviewJob) -> None:
        """Queue `job`, replacing a waiting job for the same PR, or raise `QueueFull`."""
        key = _key(job)
        with self._cond:
            if not self._accepting:
                raise QueueFull
            running = self._running.get(key)
            if running is not None and running.job.head_sha != job.head_sha:
                running.superseded.set()
                log.info(
                    "running job superseded by a newer commit",
                    extra=job_log_fields(job) | {"replaced_job_id": running.job.job_id, "outcome": "superseding"},
                )
            replaced = self._waiting.get(key)
            if replaced is None and len(self._waiting) >= self.max_waiting:
                raise QueueFull
            self._waiting[key] = job  # an existing key keeps its place in line
            # notify_all, not notify: the one woken could be `wait_until_idle` or a worker that
            # can't take this PR, and the job would sit until something else wakes a worker.
            self._cond.notify_all()
        if replaced is not None:
            log.info(
                "job coalesced",
                extra=job_log_fields(job) | {"replaced_job_id": replaced.job_id, "outcome": "coalesced"},
            )

    # -----------------------------------------------------------------------
    # Introspection (logs, tests)
    # -----------------------------------------------------------------------

    @property
    def waiting(self) -> int:
        with self._cond:
            return len(self._waiting)

    @property
    def running(self) -> int:
        with self._cond:
            return len(self._running)

    def wait_until_idle(self, timeout: float) -> bool:
        """Block until nothing waits or runs (True), or the timeout passes (False)."""
        with self._cond:
            return self._cond.wait_for(lambda: not self._waiting and not self._running, timeout)

    # -----------------------------------------------------------------------
    # Workers
    # -----------------------------------------------------------------------

    def _next(self) -> tuple[PullRequestKey, _Running] | None:
        """The oldest waiting job whose PR has no running job; None when stopping. Blocks."""
        with self._cond:
            while True:
                if self._stopping:
                    return None
                for key, job in self._waiting.items():
                    if key not in self._running:
                        del self._waiting[key]
                        entry = _Running(job=job, superseded=threading.Event())
                        self._running[key] = entry
                        return key, entry
                self._cond.wait()

    def _work(self) -> None:
        while (picked := self._next()) is not None:
            key, entry = picked
            try:
                self._handler(entry.job, entry.superseded.is_set)
            except Exception as exc:  # noqa: BLE001 - a bug in a job must not kill its worker
                log.error(
                    "job crashed",
                    extra=job_log_fields(entry.job) | {"outcome": "crashed"} | error_fields(exc),
                )
            finally:
                with self._cond:
                    del self._running[key]
                    self._cond.notify_all()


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

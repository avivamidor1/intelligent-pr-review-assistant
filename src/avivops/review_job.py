"""One review, end to end (M4.2): GitHub → adapter → engine → renderer → one PR comment.

Design: docs/avivops/phase-1/02-architecture.md (§3, §8, D4, D5) and 08-m4-plan.md ("The job").

`ReviewRunner` is the worker queue's handler (M4.1). For a `ReviewJob` (IDs only) it:
 1. gets an installation token scoped to the job's repository (M3, cached),
 2. reads the PR; skips it when it's closed, a draft, or has moved on to a newer commit,
 3. finds our comment: written by our App (`performed_via_github_app.client_id`) AND starting
    with our marker. Anyone can type the marker; only our App can be its author. A comment
    that already reviewed this commit means there's nothing to do (a failure notice doesn't
    count, so a failed commit is retried),
 4. reads the files → `PRInput` (M1.4), and the repository context from the base commit (D6),
 5. stops if a newer commit of the PR is waiting (before paying for the LLM),
 6. runs the engine. If it raises (an Anthropic 401, a bug) or returns no review, the
    comment becomes the failure notice, with the job ID as the reference,
 7. checks again that the PR is open, on the same commit and not superseded,
 8. updates our comment, or creates it.

Every job ends in one log line with its outcome (the table in 08-m4-plan.md). Errors are
logged with their type and stack frames, never their message, which can quote PR content;
GitHub errors carry only method, path, status and request ID (M3).

The deadline is cooperative (decision 3): it's checked between steps; a running engine call
isn't interrupted.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from agent_workflow.schemas import ReviewOutput
from avivops.adapter import AdapterError, adapt_pull_request
from avivops.context import RepoContext, build_context, files_to_fetch
from avivops.github_auth import InstallationTokenProvider
from avivops.github_client import GitHubClient, IssueComment
from avivops.github_http import GitHubError, GitHubNotFound
from avivops.logging import error_fields, get_logger
from avivops.queue import ReviewJob, Superseded, job_log_fields
from avivops.render import parse_marker, render_failure, render_review

log = get_logger("review_job")

# The engine: `build_graph().invoke` in the service, a fake in tests. GraphInput → GraphOutput.
Engine = Callable[[dict[str, Any]], Mapping[str, Any]]

OUTCOME_LEVELS = {
    "full": logging.INFO,
    "skipped": logging.INFO,
    "degraded": logging.WARNING,
    "fallback": logging.WARNING,
    "adapter_error": logging.WARNING,
    "fatal": logging.ERROR,
    "github_error": logging.ERROR,
    "timeout": logging.ERROR,
}


@dataclass(frozen=True)
class JobResult:
    outcome: str  # a key of OUTCOME_LEVELS
    reason: str | None = None
    comment_id: int | None = None
    risk_level: str | None = None
    degraded: tuple[str, ...] = ()


class _Stop(Exception):
    """Ends a job early with a result (a skip, a timeout)."""

    def __init__(self, outcome: str, reason: str) -> None:
        super().__init__(reason)
        self.result = JobResult(outcome=outcome, reason=reason)


# ---------------------------------------------------------------------------
# Repository context (D6): shared with the M3.4 dry-run
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ContextSummary:
    tree_paths: int
    tree_truncated: bool
    fetched: tuple[str, ...]
    missing: tuple[str, ...]  # listed in the tree, but no text came back (binary, 404)
    context: RepoContext


def fetch_context(client: GitHubClient, base_sha: str) -> ContextSummary:
    """The repository context from the base commit, so a PR can't write its own (D6)."""
    listing = client.get_tree_paths(base_sha)
    texts: dict[str, str] = {}
    missing: list[str] = []
    for path in files_to_fetch(listing.paths):
        found = client.get_file_text(path, base_sha)
        if found is None:
            missing.append(path)
        else:
            texts[path] = found.text
    return ContextSummary(
        tree_paths=len(listing.paths),
        tree_truncated=listing.truncated,
        fetched=tuple(texts),
        missing=tuple(missing),
        context=build_context(texts, listing.paths),
    )


# ---------------------------------------------------------------------------
# The job
# ---------------------------------------------------------------------------


class ReviewRunner:
    """Runs review jobs. One instance is shared by all workers; it keeps no per-job state."""

    def __init__(
        self,
        http: httpx.Client,
        tokens: InstallationTokenProvider,
        *,
        app_client_id: str,
        engine: Engine,
        job_timeout_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = http
        self._tokens = tokens
        self._app_client_id = app_client_id
        self._engine = engine
        self._job_timeout_s = job_timeout_s
        self._clock = clock

    def __call__(self, job: ReviewJob, superseded: Superseded) -> JobResult:
        started = self._clock()
        fields: dict[str, object] = {}
        try:
            result = self._run(job, superseded, deadline=started + self._job_timeout_s)
        except _Stop as stop:
            result = stop.result
        except GitHubNotFound as exc:  # PR deleted, App uninstalled or repository removed
            result = JobResult(outcome="skipped", reason="not_found")
            fields = _github_fields(exc)
        except GitHubError as exc:
            result = JobResult(outcome="github_error", reason=type(exc).__name__)
            fields = _github_fields(exc) | error_fields(exc)
        except AdapterError as exc:  # its message can name PR data: type and frames only
            result = JobResult(outcome="adapter_error", reason="unexpected_github_data")
            fields = error_fields(exc)

        log.log(
            OUTCOME_LEVELS[result.outcome],
            "review job finished",
            extra=job_log_fields(job)
            | fields
            | {
                "outcome": result.outcome,
                "reason": result.reason,
                "comment_id": result.comment_id,
                "risk_level": result.risk_level,
                "degraded": list(result.degraded) or None,
                "duration_ms": round((self._clock() - started) * 1000),
            },
        )
        return result

    def _run(self, job: ReviewJob, superseded: Superseded, *, deadline: float) -> JobResult:
        client = GitHubClient(
            self._http, self._tokens, job.installation_id, job.repo_id, job.repo_full_name
        )

        # 1–2. The PR, as it is now.
        pull = client.get_pull(job.pr_number)
        _check_pull(pull, job)

        # 3. Our comment, if any.
        self._check_deadline(deadline)
        ours = self._our_comment(client, job)
        if ours is not None:
            found = parse_marker(ours.body)
            if found is not None and found.sha == job.head_sha and not found.failed:
                raise _Stop("skipped", "already_reviewed")

        # 4. What to review, and the repository's context.
        self._check_deadline(deadline)
        files, _ = client.list_pull_files(job.pr_number)
        adapted = adapt_pull_request(pull, files)
        self._check_deadline(deadline)
        context = fetch_context(client, _base_sha(pull)).context

        # 5. Nothing paid for yet: stop here if a newer commit is waiting.
        if superseded():
            raise _Stop("skipped", "superseded")
        self._check_deadline(deadline)

        # 6. The engine.
        output, degraded, fallback = self._review(job, adapted.raw_pr, context.markdown)
        if output is None:
            body = render_failure(head_sha=job.head_sha, reference=job.job_id)
            outcome = "fatal"
        else:
            body = render_review(
                output,
                head_sha=job.head_sha,
                degraded=degraded,
                fallback=fallback,
                context_provenance=context.provenance(),
                notes=adapted.notes,
            )
            outcome = "fallback" if fallback else "degraded" if degraded else "full"

        # 7. Still the right commit to comment on?
        if superseded():
            raise _Stop("skipped", "superseded")
        self._check_deadline(deadline)
        _check_pull(client.get_pull(job.pr_number), job)

        # 8. Post.
        if ours is not None:
            posted = client.update_issue_comment(ours.id, body)
        else:
            posted = client.create_issue_comment(job.pr_number, body)
        return JobResult(
            outcome=outcome,
            comment_id=posted.id,
            risk_level=output.risk_level if output is not None else None,
            degraded=tuple(degraded),
        )

    def _our_comment(self, client: GitHubClient, job: ReviewJob) -> IssueComment | None:
        ours = [
            comment
            for comment in client.list_issue_comments(job.pr_number)
            if comment.app_client_id == self._app_client_id and parse_marker(comment.body)
        ]
        if len(ours) > 1:
            log.warning(
                "several AvivOps comments on one PR; updating the oldest",
                extra=job_log_fields(job) | {"comment_id": ours[0].id},
            )
        return ours[0] if ours else None

    def _review(
        self, job: ReviewJob, raw_pr: dict[str, Any], project_context: str
    ) -> tuple[ReviewOutput | None, list[str], bool]:
        """(output, degraded stages, fallback). Output None: the engine failed (fatal)."""
        try:
            result = self._engine({"raw_pr": raw_pr, "project_context": project_context})
        except Exception as exc:  # noqa: BLE001 - any engine failure becomes the failure notice
            log.error("review engine failed", extra=job_log_fields(job) | error_fields(exc))
            return None, [], False
        output = result.get("output")
        if not isinstance(output, ReviewOutput):
            log.error("review engine returned no review", extra=job_log_fields(job))
            return None, [], False
        return output, list(result.get("degraded") or []), bool(result.get("fallback"))

    def _check_deadline(self, deadline: float) -> None:
        if self._clock() > deadline:
            raise _Stop("timeout", "job_timeout")


def _check_pull(pull: Mapping[str, Any], job: ReviewJob) -> None:
    """Skip a PR that's not ours to review now: another repository, closed, draft, moved on."""
    base = pull.get("base") if isinstance(pull.get("base"), dict) else {}
    base_repo = base.get("repo") if isinstance(base.get("repo"), dict) else {}
    if base_repo.get("id") != job.repo_id:
        raise _Stop("skipped", "repository_mismatch")
    if pull.get("state") != "open":
        raise _Stop("skipped", "pr_closed")
    if pull.get("draft") is True:
        raise _Stop("skipped", "draft")
    head = pull.get("head") if isinstance(pull.get("head"), dict) else {}
    if head.get("sha") != job.head_sha:
        raise _Stop("skipped", "stale")


def _base_sha(pull: Mapping[str, Any]) -> str:
    base = pull.get("base") if isinstance(pull.get("base"), dict) else {}
    return str(base.get("sha", ""))


def _github_fields(exc: GitHubError) -> dict[str, object]:
    return {
        "method": exc.method,
        "path": exc.path,
        "status": exc.status,
        "github_request_id": exc.request_id,
    }

"""GitHub pull request → the engine's input (M1.4). Pure: the service fetches, this maps.

Design: docs/avivops/phase-1/05-m1-plan.md (M1.4). Inputs are the REST API's responses:
- `GET /repos/{owner}/{repo}/pulls/{number}` (the pull request),
- `GET /repos/{owner}/{repo}/pulls/{number}/files` (every page, concatenated).

GitHub's per-file `patch` is already in the engine's diff format (hunks starting at `@@`, no
`diff --git` header), so it's passed through unchanged: quoted evidence must match it.

The engine does the rest (docs/PLAN.md §3.1, §9): a missing patch with reported changes is
"malformed" and routes to a full review; a lockfile stays mechanical; a pure rename with no
patch is mechanical. The one gap: GitHub omits the patch of a binary file without saying
it's binary, so the adapter adds git's own marker for files that are certainly binary (see
`BINARY_EXTENSIONS`). Anything else without a patch is left for the engine to treat as
unknown, which routes it to a full review: the safe default.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from pydantic import BaseModel, ConfigDict, NonNegativeInt, TypeAdapter, ValidationError

from agent_workflow.schemas import PRInput

# The `files` endpoint lists at most this many files (GitHub REST docs, "List pull requests
# files"). A larger PR is reviewed on the files GitHub returns, and the review says so.
GITHUB_MAX_LISTED_FILES = 3_000

# GitHub's file statuses → the engine's (added, modified, deleted, renamed). Listed in full so
# the engine never has to guess: "copied" is a new file; "changed" (e.g. a mode change) and
# "unchanged" (a file GitHub lists with no content change) are modifications.
STATUS_MAP = {
    "added": "added",
    "removed": "deleted",
    "modified": "modified",
    "renamed": "renamed",
    "copied": "added",
    "changed": "modified",
    "unchanged": "modified",
}

# Files with these extensions, no patch and no line counts are binary for certain: images,
# fonts, documents and media. Deliberately NOT here: executables, libraries and archives
# (.exe, .so, .dll, .jar, .whl, .zip…). An unexpected one of those is worth a full review,
# which is what the engine gives a patchless file it can't classify. SVG is text: GitHub
# sends its patch.
BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff", ".avif",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".pdf", ".mp3", ".mp4", ".wav", ".ogg", ".webm", ".mov",
})


class AdapterError(ValueError):
    """The GitHub data can't be turned into a review input (unexpected shape, or no files)."""


@dataclass(frozen=True)
class AdaptedPR:
    raw_pr: dict[str, Any]  # the graph's `raw_pr`, already valid as PRInput
    notes: tuple[str, ...]  # for the review comment, e.g. a file list GitHub cut short


# ---------------------------------------------------------------------------
# The parts of GitHub's responses that are read. Everything else is ignored.
# ---------------------------------------------------------------------------


class _GitHubUser(BaseModel):
    model_config = ConfigDict(extra="ignore")
    login: str = ""


class _GitHubRef(BaseModel):
    model_config = ConfigDict(extra="ignore")
    sha: str


class _GitHubPull(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str
    body: str | None = None
    user: _GitHubUser | None = None  # None for a deleted account
    base: _GitHubRef
    head: _GitHubRef
    changed_files: NonNegativeInt | None = None
    additions: NonNegativeInt | None = None
    deletions: NonNegativeInt | None = None


class _GitHubFile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    filename: str
    status: str
    additions: NonNegativeInt
    deletions: NonNegativeInt
    patch: str | None = None  # absent for binary files and diffs GitHub finds too large
    previous_filename: str | None = None


_FILES = TypeAdapter(list[_GitHubFile])


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------


def adapt_pull_request(pull: Mapping[str, Any], files: Sequence[Mapping[str, Any]]) -> AdaptedPR:
    """Map a pull request and its files to the engine's `raw_pr`.

    Raises AdapterError when GitHub's data doesn't have the expected shape, or when the PR
    has no changed files (there's nothing to review, and the engine requires at least one).
    """
    try:
        pr = _GitHubPull.model_validate(pull)
        changed = _FILES.validate_python(list(files))  # errors name the file's index
    except ValidationError as err:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or '(root)'}: {e['msg']}" for e in err.errors())
        raise AdapterError(f"unexpected GitHub data: {problems}") from err
    if not changed:
        raise AdapterError("the pull request has no changed files")

    raw_pr: dict[str, Any] = {
        "pr_title": pr.title,
        "pr_description": pr.body or "",
        "author": pr.user.login if pr.user else "",
        "base_commit": pr.base.sha,
        "head_commit": pr.head.sha,
        "files_changed": pr.changed_files,
        "total_additions": pr.additions,
        "total_deletions": pr.deletions,
        "changed_files": [_file(item) for item in changed],
    }
    PRInput.model_validate(raw_pr)  # the engine's contract; can't fail for valid GitHub data

    notes: list[str] = []
    if pr.changed_files is not None and pr.changed_files > len(changed):
        notes.append(
            f"GitHub listed {len(changed):,} of the {pr.changed_files:,} changed files "
            f"(its API lists at most {GITHUB_MAX_LISTED_FILES:,}); the others were not reviewed."
        )
    return AdaptedPR(raw_pr=raw_pr, notes=tuple(notes))


def _file(item: _GitHubFile) -> dict[str, Any]:
    status = STATUS_MAP.get(item.status, item.status)  # an unknown status: the engine maps and warns (§9)
    diff = item.patch or ""
    if not diff and item.additions == 0 and item.deletions == 0 and _is_binary(item.filename):
        diff = _binary_marker(item, status)
    return {
        "path": item.filename,
        "status": status,
        "lines_added": item.additions,
        "lines_removed": item.deletions,
        "diff": diff,
    }


def _is_binary(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in BINARY_EXTENSIONS


def _binary_marker(item: _GitHubFile, status: str) -> str:
    """git's line for a binary file, which the engine's noise filter recognises (§3.1)."""
    old = "/dev/null" if status == "added" else f"a/{item.previous_filename or item.filename}"
    new = "/dev/null" if status == "deleted" else f"b/{item.filename}"
    return f"Binary files {old} and {new} differ"

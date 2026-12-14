"""Dry-run against real GitHub (M3.4): fetch a PR as the App and print the engine's input.

    uv run python -m avivops.dry_run --installation-id N --repo owner/name --repo-id N \\
        --pr N [--context] [--verbose]

Runs the whole M3 path: App JWT → installation token (scoped to the repository) → pull request
→ files → the M1.4 adapter → a validated `PRInput`. With `--context`, also the repository
context the way M4 will build it: the tree at the base commit → `files_to_fetch` → each file
at the base commit → `build_context` (M1.3). No LLM call, and nothing is written to GitHub.

stdout carries only the `PRInput` JSON (so it can be piped to `jq` or a file); a summary goes
to stderr. The token, the JWT and the key are never printed. The service's JSON logger isn't
turned on here, because it writes to stdout; warnings appear on stderr as plain text, and
`--verbose` adds the per-request debug lines (metadata only).

Exit codes: 0 ok · 2 bad arguments · 3 settings · 4 GitHub · 5 adapter or repository mismatch.

Design: docs/avivops/phase-1/07-m3-plan.md (M3.4).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TextIO

import httpx
from dotenv import find_dotenv, load_dotenv

from agent_workflow.schemas import PRInput
from avivops.adapter import AdapterError, adapt_pull_request
from avivops.context import RepoContext, build_context, files_to_fetch
from avivops.github_auth import InstallationTokenProvider
from avivops.github_client import GitHubClient
from avivops.github_http import GitHubError, new_http_client
from avivops.settings import SettingsError, load_github_app_settings

EXIT_OK = 0
EXIT_SETTINGS = 3
EXIT_GITHUB = 4
EXIT_ADAPTER = 5


class RepositoryMismatch(Exception):
    """The PR's base repository isn't the one named on the command line."""


@dataclass(frozen=True)
class ContextSummary:
    tree_paths: int
    tree_truncated: bool
    fetched: tuple[str, ...]
    missing: tuple[str, ...]  # listed in the tree, but no text came back (binary, 404)
    context: RepoContext


@dataclass(frozen=True)
class DryRunResult:
    raw_pr: dict[str, Any]
    notes: tuple[str, ...]
    base_sha: str
    head_sha: str
    files: int
    files_truncated: bool
    context: ContextSummary | None


def run_dry_run(client: GitHubClient, pr_number: int, *, with_context: bool) -> DryRunResult:
    """Fetch and adapt one PR (and optionally its repository context). Reads only."""
    pull = client.get_pull(pr_number)
    base = pull.get("base") if isinstance(pull.get("base"), dict) else {}
    base_repo = base.get("repo") if isinstance(base.get("repo"), dict) else {}
    if base_repo.get("id") != client.repository_id or base_repo.get("full_name") != client.repo:
        raise RepositoryMismatch(
            f"PR #{pr_number}'s base repository doesn't match --repo / --repo-id"
        )

    files, files_truncated = client.list_pull_files(pr_number)
    adapted = adapt_pull_request(pull, files)
    PRInput.model_validate(adapted.raw_pr)  # the adapter promises this; the dry-run proves it

    base_sha = str(base.get("sha", ""))
    head = pull.get("head") if isinstance(pull.get("head"), dict) else {}
    summary = _context(client, base_sha) if with_context else None
    return DryRunResult(
        raw_pr=adapted.raw_pr,
        notes=adapted.notes,
        base_sha=base_sha,
        head_sha=str(head.get("sha", "")),
        files=len(files),
        files_truncated=files_truncated,
        context=summary,
    )


def _context(client: GitHubClient, base_sha: str) -> ContextSummary:
    """The repository context from the base commit, in the order M4 will use."""
    listing = client.get_tree_paths(base_sha)
    texts: dict[str, str] = {}
    missing: list[str] = []
    for path in files_to_fetch(listing.paths):
        found = client.get_file_text(path, base_sha)
        if found is None:
            missing.append(path)
        else:
            texts[path] = found.text
    context = build_context(texts, listing.paths)
    return ContextSummary(
        tree_paths=len(listing.paths),
        tree_truncated=listing.truncated,
        fetched=tuple(texts),
        missing=tuple(missing),
        context=context,
    )


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _positive_int(raw: str) -> int:
    if not raw.isdigit() or int(raw) <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return int(raw)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m avivops.dry_run",
        description="Fetch a PR as the GitHub App and print the engine's PRInput JSON. "
        "No LLM call; nothing is written to GitHub.",
    )
    parser.add_argument("--installation-id", type=_positive_int, required=True)
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--repo-id", type=_positive_int, required=True,
                        help="numeric ID: gh api repos/OWNER/NAME --jq .id")
    parser.add_argument("--pr", type=_positive_int, required=True)
    parser.add_argument("--context", action="store_true",
                        help="also build the repository context from the base commit")
    parser.add_argument("--verbose", action="store_true", help="per-request debug lines on stderr")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    transport: httpx.BaseTransport | None = None,
) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:  # argparse: 2 for bad arguments, 0 for --help
        return int(exc.code or 0)

    if env is None:
        load_dotenv(find_dotenv(usecwd=True))
    _quiet_logging(stderr, verbose=args.verbose)

    def say(line: str) -> None:
        print(line, file=stderr)

    try:
        app = load_github_app_settings(env)
    except SettingsError as exc:
        say(f"settings error: {exc}")
        return EXIT_SETTINGS

    with new_http_client(transport) as http:
        tokens = InstallationTokenProvider(app, http)
        try:
            client = GitHubClient(http, tokens, args.installation_id, args.repo_id, args.repo)
        except ValueError as exc:
            say(f"bad arguments: {exc}")
            return 2
        try:
            result = run_dry_run(client, args.pr, with_context=args.context)
            token = tokens.get(args.installation_id, args.repo_id)  # cached: no new request
        except GitHubError as exc:
            say(f"GitHub error: {exc} (request id: {exc.request_id or 'n/a'})")
            return EXIT_GITHUB
        except (AdapterError, RepositoryMismatch) as exc:
            say(f"error: {exc}")
            return EXIT_ADAPTER

    print(json.dumps(result.raw_pr, indent=2, ensure_ascii=False), file=stdout)
    _summary(say, args, result, token.expires_at)
    return EXIT_OK


def _summary(say, args: argparse.Namespace, result: DryRunResult, token_expires_at: float) -> None:
    expires = datetime.fromtimestamp(token_expires_at, UTC).isoformat(timespec="seconds")
    say(f"Repository:  {args.repo} (id {args.repo_id}), installation {args.installation_id}")
    say(f"PR #{args.pr}:      base {result.base_sha[:12]} · head {result.head_sha[:12]}")
    cut = " (GitHub's list was cut short)" if result.files_truncated else ""
    say(f"Files:       {result.files}{cut}")
    for note in result.notes:
        say(f"Note:        {note}")
    say("PRInput:     valid")
    say(f"Token:       repo-scoped installation token, expires {expires}")
    if result.context is not None:
        summary = result.context
        tree_cut = " (truncated by GitHub)" if summary.tree_truncated else ""
        say(f"Tree:        {summary.tree_paths} paths{tree_cut}")
        say(f"Fetched:     {', '.join(summary.fetched) or 'nothing'}")
        if summary.missing:
            say(f"No text:     {', '.join(summary.missing)}")
        say(f"Context:     {len(summary.context.markdown):,} characters")
        say(summary.context.provenance())


def _quiet_logging(stderr: TextIO, *, verbose: bool) -> None:
    """Plain-text logs on stderr (never stdout): warnings, or everything with --verbose."""
    logger = logging.getLogger("avivops")
    logger.handlers.clear()
    handler = logging.StreamHandler(stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG if verbose else logging.WARNING)
    logger.propagate = False


if __name__ == "__main__":
    sys.exit(main())

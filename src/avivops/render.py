"""Review → GitHub PR comment (M1.5). Pure: no I/O.

Design: docs/avivops/phase-1/02-architecture.md (D5, §7, §8) and 05-m1-plan.md (M1.5).

One comment per PR, updated in place on every push. It starts with a hidden marker,
`<!-- avivops:review v1 sha=<head sha> -->`, which the service uses to find its own comment
(together with the comment's author, which must be the App) and to see which commit it
reviewed (`parse_marker`). A failure notice's marker ends in ` state=failed` (M4.2), so a
commit whose review failed isn't taken as reviewed.

Everything the model wrote is untrusted: it's derived from PR content, which can carry
prompt injection. Before it reaches GitHub, the renderer:
- breaks `@mentions` and `#123` / `GH-123` references with a zero-width space, so a review
  can't ping people or put backlinks into other issues and PRs,
- escapes `<`, so model text can't open HTML (an image that tracks readers, a `<details>`
  that hides content) or forge our marker,
- turns inline links and images (`[text](url)`, `![alt](url)`) into plain text,
- writes each paragraph on one line, with a leading Markdown block character escaped, so
  model text can't add headings, quotes or rules that look like the comment's own structure,
- caps every field, then the whole body, under GitHub's 65,536-character comment limit.
Bare URLs still auto-link on GitHub; that's accepted (they're shown as written).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple

from agent_workflow.schemas import ReviewOutput

MARKER_VERSION = "v1"
_SHA = re.compile(r"[0-9a-f]{7,40}")
_FAILED_STATE = "state=failed"
_MARKER = re.compile(
    rf"\A<!-- avivops:review {MARKER_VERSION} sha=([0-9a-f]{{7,40}})( {_FAILED_STATE})? -->"
)

# GitHub rejects a comment over 65,536 characters; the margin leaves room for its own
# counting and for the zero-width spaces neutralising adds.
MAX_COMMENT_CHARS = 60_000
# Per-field caps, so the fixed parts stay small and the trace absorbs the rest.
MAX_REASONING_CHARS = 6_000
MAX_IMPACT_CHARS = 3_000
MAX_FOCUS_AREA_CHARS = 1_000
MAX_TRACE_LINE_CHARS = 500
MAX_NOTE_CHARS = 500
MAX_PROVENANCE_CHARS = 1_000

_RISK_LABEL = {"low": "🟢 Low", "medium": "🟡 Medium", "high": "🔴 High"}
# The engine's degraded stage names, as a reader would say them.
_STAGE_NAMES = {
    "architecture_analyst": "the architecture analysis",
    "risk_agent": "the risk analysis",
    "synthesize": "the review synthesis",
}
_FALLBACK_NOTICE = "This is a rule-based fallback review, not an AI-generated review."
_DISCLAIMER = (
    "Automated review by AvivOps. It sees the PR's diff and the repository context named "
    "here, not the whole codebase: verify before acting on it."
)


class RenderError(ValueError):
    """The input can't be rendered safely (e.g. a head SHA that isn't a commit SHA)."""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def render_review(
    output: ReviewOutput,
    *,
    head_sha: str,
    degraded: Sequence[str] = (),
    fallback: bool = False,
    context_provenance: str | None = None,
    notes: Sequence[str] = (),
) -> str:
    """The comment body for a finished review (full, degraded or rule-based fallback)."""
    head = [
        marker(head_sha),
        "## AvivOps review",
        (
            f"**Risk: {_RISK_LABEL[output.risk_level]}** · Complexity {output.complexity_score:g}/10 · "
            f"Confidence {output.confidence:.2f}"
        ),
    ]
    warnings = []
    if degraded:
        stages = ", ".join(_STAGE_NAMES.get(name, _text(name, 100)) for name in degraded)
        warnings.append(f"⚠️ **Degraded review:** {stages} failed; the review continues without it.")
    if fallback:
        warnings.append(f"⚠️ **{_FALLBACK_NOTICE}**")
    if warnings:
        head.append("\n".join(f"> {line}" for line in warnings))

    body = [
        "### Why this risk level",
        _paragraphs(output.risk_reasoning, MAX_REASONING_CHARS),
        "### Architectural impact",
        _paragraphs(output.architectural_impact, MAX_IMPACT_CHARS),
        "### Where to focus",
        "\n".join(f"{i}. {_focus_area(area)}" for i, area in enumerate(output.review_focus_areas, start=1))
        or "_No focus areas._",
    ]
    if notes:
        body += ["### Notes", "\n".join(f"- {_text(note, MAX_NOTE_CHARS)}" for note in notes)]

    footer = f"<sub>Reviewed commit `{head_sha[:7]}`"
    if context_provenance:
        footer += f" · {_text(context_provenance, MAX_PROVENANCE_CHARS)}"
    footer += f" · {_DISCLAIMER}</sub>"

    fixed = "\n\n".join([*head, *body])
    tail = f"---\n{footer}"
    room = MAX_COMMENT_CHARS - len(fixed) - len(tail) - 4  # 4: the two blank lines around the trace
    return "\n\n".join([fixed, _trace(output.reasoning_trace, room), tail]) + "\n"


def render_failure(*, head_sha: str, reference: str) -> str:
    """The comment body when no review could be produced (a fatal error, §8). `reference` is
    our job ID, so the logs can be found; it never carries the error itself. Its marker says
    `state=failed`, so the service retries the same commit instead of calling it reviewed."""
    ref = _text(reference, 100)
    return (
        f"{marker(head_sha, failed=True)}\n\n## AvivOps review\n\n"
        f"> ⚠️ **AvivOps could not review this commit.** The error was logged with reference "
        f"`{ref}`. Pushing a new commit retries the review.\n\n"
        f"---\n<sub>Commit `{head_sha[:7]}` · {_DISCLAIMER}</sub>\n"
    )


class Marker(NamedTuple):
    sha: str  # the head SHA the comment is about
    failed: bool  # a failure notice, not a review


def marker(head_sha: str, *, failed: bool = False) -> str:
    """The hidden first line of every AvivOps comment."""
    if not _SHA.fullmatch(head_sha):
        raise RenderError(f"not a commit SHA: {head_sha[:50]!r}")
    state = f" {_FAILED_STATE}" if failed else ""
    return f"<!-- avivops:review {MARKER_VERSION} sha={head_sha}{state} -->"


def parse_marker(body: str) -> Marker | None:
    """Our marker, if `body` starts with it; otherwise None. The service must also check that
    the comment's author is the App: anyone can type this line."""
    found = _MARKER.match(body)
    return Marker(sha=found.group(1), failed=found.group(2) is not None) if found else None


# ---------------------------------------------------------------------------
# Neutralising model text
# ---------------------------------------------------------------------------

_ZWSP = "\u200b"
_MENTION = re.compile(r"@(?=[A-Za-z0-9])")  # @user, @org/team
_REFERENCE = re.compile(r"(#|\bGH-)(?=\d)", re.IGNORECASE)  # #123, owner/repo#123, GH-123
_INLINE_LINK = re.compile(r"!?\[([^\]\n]*)\]\(([^)\n]*)\)")  # [text](url), ![alt](url)
_BLOCK_START = re.compile(r"^(\s*)([#>*+\-=|]|\d+[.)])")  # would start a Markdown block
_WHITESPACE = re.compile(r"\s+")


def _neutralise(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;")
    text = _INLINE_LINK.sub(lambda m: f"{m.group(1)} ({m.group(2)})" if m.group(2) else m.group(1), text)
    text = _MENTION.sub("@" + _ZWSP, text)
    return _REFERENCE.sub(lambda m: m.group(1) + _ZWSP, text)


def _text(text: str, limit: int) -> str:
    """Model text as one safe line, at most `limit` characters."""
    line = _WHITESPACE.sub(" ", _neutralise(text)).strip()
    # Escape the punctuation that starts the block: `\#`, `\>`, and `1\.` for a numbered list
    # (a backslash before a digit isn't an escape in Markdown, it would show).
    line = _BLOCK_START.sub(lambda m: f"{m.group(1)}{m.group(2)[:-1]}\\{m.group(2)[-1]}", line)
    return _cut(line, limit)


def _paragraphs(text: str, limit: int) -> str:
    """Model text as paragraphs (blank-line separated), each one safe line; `limit` overall."""
    parts = [_text(part, limit) for part in re.split(r"\n\s*\n", text.strip()) if part.strip()]
    return _cut("\n\n".join(parts), limit) or "_None given._"


def _focus_area(area: str) -> str:
    """`path: concern` with the path as code. Paths come from the PR too: a backtick in one
    falls back to plain (neutralised) text."""
    path, sep, concern = area.partition(": ")
    if sep and path and "`" not in path and "\n" not in path:
        return _cut(f"`{path}`: {_text(concern, MAX_FOCUS_AREA_CHARS)}", MAX_FOCUS_AREA_CHARS)
    return _text(area, MAX_FOCUS_AREA_CHARS)


def _trace(steps: Sequence[str], room: int) -> str:
    """The reasoning trace, folded away; whole steps only, within `room` characters."""
    head = f"<details>\n<summary>Reasoning trace ({len(steps)} steps)</summary>\n\n"
    tail = "\n\n</details>"
    budget = room - len(head) - len(tail) - 40  # 40: the "… N more steps" line
    lines: list[str] = []
    for step in steps:
        line = f"- {_text(step, MAX_TRACE_LINE_CHARS)}"
        if len(line) + 1 > budget:
            lines.append(f"- … {len(steps) - len(lines)} more steps not shown")
            break
        lines.append(line)
        budget -= len(line) + 1
    return head + ("\n".join(lines) or "- (empty)") + tail


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"

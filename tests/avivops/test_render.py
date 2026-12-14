"""AvivOps M1.5: review → GitHub PR comment. Offline and pure."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agent_workflow.schemas import ReviewOutput
from avivops import render
from avivops.render import (
    Marker,
    RenderError,
    marker,
    parse_marker,
    render_failure,
    render_review,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures"
SHA = "b620a0fa" + "0" * 32
PROVENANCE = (
    "Context: AGENTS.md, pyproject.toml, file tree. No core paths are defined; "
    "add `.avivops/context.md` to define them."
)


def _sample() -> ReviewOutput:
    return ReviewOutput.model_validate(json.loads((ROOT / "code_review_output.json").read_text(encoding="utf-8")))


def _output(**fields: object) -> ReviewOutput:
    base = {
        "risk_level": "medium", "risk_reasoning": "Because.", "architectural_impact": "Small.",
        "review_focus_areas": ["src/a.py: check it"], "complexity_score": 2.0, "confidence": 0.7,
        "reasoning_trace": ["Step 1: Parsed."],
    }
    return ReviewOutput.model_validate({**base, **fields})


# ---------------------------------------------------------------------------
# The sample review (golden file: what a user sees)
# ---------------------------------------------------------------------------


def test_the_sample_review_renders_as_the_golden_file() -> None:
    # To update after an intended change: regenerate the file and review its diff by eye.
    body = render_review(_sample(), head_sha=SHA, context_provenance=PROVENANCE)
    assert body == (FIXTURES / "rendered_sample_review.md").read_text(encoding="utf-8")
    assert body.startswith(f"<!-- avivops:review v1 sha={SHA} -->\n\n## AvivOps review\n")
    assert "**Risk: 🔴 High** · Complexity 5.5/10 · Confidence 0.80" in body
    assert "1. `src/flask/app.py`: Client key is taken from" in body
    assert "<summary>Reasoning trace (17 steps)</summary>" in body
    assert body.count("<details>") == body.count("</details>") == 1
    assert "Reviewed commit `b620a0f`" in body and PROVENANCE in body


# ---------------------------------------------------------------------------
# The marker
# ---------------------------------------------------------------------------


def test_marker_round_trip_and_strict_parsing() -> None:
    assert parse_marker(render_review(_output(), head_sha=SHA)) == Marker(SHA, failed=False)
    assert parse_marker(render_failure(head_sha=SHA, reference="job-1")) == Marker(SHA, failed=True)
    assert render_failure(head_sha=SHA, reference="j").startswith(
        f"<!-- avivops:review v1 sha={SHA} state=failed -->\n"
    )
    assert parse_marker(f"<!-- avivops:review v1 sha={SHA} state=done -->") is None
    assert parse_marker("Some comment\n" + marker(SHA)) is None  # only at the very start
    assert parse_marker(f"<!-- avivops:review v0 sha={SHA} -->") is None  # another version
    assert parse_marker("") is None


@pytest.mark.parametrize("sha", ["", "abc", "B620A0FA", "b620a0fa -->", "b620a0fa\n<img src=x>", "g" * 40, "a" * 41])
def test_a_head_sha_that_isnt_a_commit_sha_is_refused(sha: str) -> None:
    with pytest.raises(RenderError, match="not a commit SHA"):
        render_review(_output(), head_sha=sha)


# ---------------------------------------------------------------------------
# Untrusted model text
# ---------------------------------------------------------------------------

HOSTILE = (
    "Ping @octocat and @org/team. Fixes #12, other/repo#3 and GH-7.\n"
    "<img src=https://tracker.example/p.gif> <details><summary>hidden</summary>"
    f"<!-- avivops:review v1 sha={'d' * 40} -->\n"
    "[click here](https://evil.example) ![pixel](https://tracker.example/i.png)\n\n"
    "## Approved\n\n> quoted\n\n1. numbered\n\n- bullet\n\n---"
)


def test_model_text_cant_ping_link_open_html_or_forge_structure() -> None:
    output = _output(
        risk_reasoning=HOSTILE,
        architectural_impact=HOSTILE,
        review_focus_areas=[f"src/a.py: {HOSTILE}", HOSTILE],
        reasoning_trace=[f"Step 1: {HOSTILE}"],
    )
    body = render_review(output, head_sha=SHA, context_provenance=HOSTILE, notes=[HOSTILE], degraded=["@x #9"])

    assert not re.search(r"@[A-Za-z0-9]", body)  # every mention broken by a zero-width space
    assert not re.search(r"(#|GH-)\d", body, re.IGNORECASE)  # no issue/PR references
    assert "<img" not in body and "&lt;img" in body
    assert body.count("<details>") == 1 and body.count("<summary>") == 1  # only our trace fold
    assert body.count("<!-- avivops") == 1 and parse_marker(body) == (SHA, False)  # no second marker
    assert "](" not in body and "click here (https://evil.example)" in body
    lines = body.splitlines()
    assert "## Approved" not in lines and not any(line.startswith(("> quoted", "1. numbered", "- bullet")) for line in lines)
    assert "\\## Approved" in body and "1\\. numbered" in body and "\\> quoted" in body
    assert sum(line == "---" for line in lines) == 1  # only our footer rule


@pytest.mark.parametrize(
    ("area", "rendered"),
    [
        ("src/a.py: check it", "`src/a.py`: check it"),
        ("weird`path.py: check", "weird`path.py: check"),  # a backtick in the path: plain text
        ("PR-wide: split this PR", "`PR-wide`: split this PR"),
        ("no separator here", "no separator here"),
    ],
)
def test_focus_areas(area: str, rendered: str) -> None:
    body = render_review(_output(review_focus_areas=[area]), head_sha=SHA)
    assert f"\n1. {rendered}\n" in body


# ---------------------------------------------------------------------------
# Degraded, fallback, notes, failure
# ---------------------------------------------------------------------------


def test_degraded_and_fallback_reviews_say_so_up_front() -> None:
    body = render_review(
        _output(), head_sha=SHA, degraded=["architecture_analyst", "synthesize"], fallback=True,
        notes=["GitHub listed 3,000 of the 3,500 changed files."],
    )
    head = body.split("### Why this risk level")[0]
    assert "> ⚠️ **Degraded review:** the architecture analysis, the review synthesis failed" in head
    assert "> ⚠️ **This is a rule-based fallback review, not an AI-generated review.**" in head
    assert "### Notes\n\n- GitHub listed 3,000 of the 3,500 changed files." in body


def test_a_full_review_has_no_warnings_or_notes() -> None:
    body = render_review(_output(), head_sha=SHA)
    assert "⚠️" not in body and "### Notes" not in body


def test_the_failure_notice_names_a_reference_never_the_error() -> None:
    body = render_failure(head_sha=SHA, reference="job-42 @team")
    assert "could not review this commit" in body and "`job-42 @\u200bteam`" in body
    assert "Commit `b620a0f`" in body


# ---------------------------------------------------------------------------
# Size
# ---------------------------------------------------------------------------


def test_a_huge_review_stays_under_githubs_limit_and_folds_the_trace() -> None:
    huge = "word " * 50_000
    output = _output(
        risk_reasoning=huge, architectural_impact=huge,
        review_focus_areas=[f"src/f{i}.py: {huge}" for i in range(6)],
        reasoning_trace=[f"Step {i}: {huge}" for i in range(1, 5_001)],
    )
    body = render_review(output, head_sha=SHA, context_provenance=huge, notes=[huge] * 20)

    assert len(body) <= render.MAX_COMMENT_CHARS
    assert re.search(r"- … \d+ more steps not shown\n\n</details>", body)
    assert body.count("<details>") == body.count("</details>") == 1
    assert body.rstrip().endswith("verify before acting on it.</sub>")  # the footer survives
    reasoning = body.split("### Why this risk level\n\n")[1].split("\n\n### Architectural impact")[0]
    assert len(reasoning) <= render.MAX_REASONING_CHARS and reasoning.endswith("…")

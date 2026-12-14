"""AvivOps M1.4: GitHub pull request → the engine's input.

The fixtures are real REST responses from public PRs, captured with `gh api` (the pull
request trimmed to the fields around those the adapter reads; the file lists unchanged):

| Fixture | What it covers |
|---|---|
| pallets/click#3910 | a renamed file with changes, an added file, 31 files |
| pallets/click#3924 | an added module, a removed module (533 lines), `uv.lock` with a patch |
| fastapi/fastapi#16683 | an added PNG: no patch, 0/0 lines |
| fastapi/fastapi#16894 | a pure rename without a patch, removed and added modules |
| pallets/flask#6168 | `uv.lock` whose patch GitHub left out (too large) |

Offline: no network, no LLM.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from agent_workflow.preprocessing import preprocess
from agent_workflow.router import decide_route
from agent_workflow.schemas import PRInput
from avivops.adapter import AdapterError, adapt_pull_request

FIXTURES = Path(__file__).parent / "fixtures" / "github"
NAMES = ["pallets_click_3910", "pallets_click_3924", "fastapi_fastapi_16683", "fastapi_fastapi_16894", "pallets_flask_6168"]


def _load(name: str) -> tuple[dict, list[dict]]:
    pull = json.loads((FIXTURES / f"{name}_pull.json").read_text(encoding="utf-8"))
    files = json.loads((FIXTURES / f"{name}_files.json").read_text(encoding="utf-8"))
    return pull, files


def _engine(raw_pr: dict) -> tuple[dict, str]:
    """The engine's file classifications and route reason (deterministic part only)."""
    result = preprocess(PRInput.model_validate(raw_pr), [])
    route, _ = decide_route(result.pr, result.classifications, result.stats)
    return result.classifications, f"{route.route}: {route.reason}"


def _file(path: str, status: str = "modified", additions: int = 1, deletions: int = 1, **extra: object) -> dict:
    item = {"filename": path, "status": status, "additions": additions, "deletions": deletions}
    if additions or deletions:
        item["patch"] = "@@ -1 +1 @@\n" + "-old\n" * deletions + "+new\n" * additions
    return {**item, **extra}


def _pull(**extra: object) -> dict:
    return {"title": "t", "body": "b", "user": {"login": "dev"}, "base": {"sha": "b1"}, "head": {"sha": "h1"}, **extra}


# ---------------------------------------------------------------------------
# Field mapping, on every real fixture
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_real_pull_requests_map_field_by_field(name: str) -> None:
    pull, files = _load(name)
    adapted = adapt_pull_request(pull, files)
    raw = adapted.raw_pr

    PRInput.model_validate(raw)
    assert (raw["pr_title"], raw["pr_description"], raw["author"]) == (pull["title"], pull["body"] or "", pull["user"]["login"])
    assert (raw["base_commit"], raw["head_commit"]) == (pull["base"]["sha"], pull["head"]["sha"])
    assert raw["files_changed"] == pull["changed_files"] == len(files)
    assert adapted.notes == ()
    for given, mapped in zip(files, raw["changed_files"], strict=True):
        assert mapped["path"] == given["filename"]
        assert (mapped["lines_added"], mapped["lines_removed"]) == (given["additions"], given["deletions"])
        if "patch" in given:
            assert mapped["diff"] == given["patch"]  # unchanged, so quoted evidence matches


# ---------------------------------------------------------------------------
# What the engine makes of them
# ---------------------------------------------------------------------------


def test_an_added_image_is_binary_and_mechanical() -> None:
    classifications, route = _engine(adapt_pull_request(*_load("fastapi_fastapi_16683")).raw_pr)
    png = classifications["docs/en/docs/img/sponsors/encore.png"]
    assert (png.status, png.category, png.filter_reason) == ("added", "mechanical", "binary or empty")
    assert route.startswith("simple: only docs and/or mechanical files")


def test_renames_and_removals() -> None:
    classifications, route = _engine(adapt_pull_request(*_load("fastapi_fastapi_16894")).raw_pr)
    assert classifications["docs_src/events/github/__init__.py"].filter_reason == "pure rename"
    assert classifications["docs_src/events/catalog/main.py"].status == "deleted"
    assert route.startswith("complex: ") and "deleted source file" in route

    classifications, _ = _engine(adapt_pull_request(*_load("pallets_click_3910")).raw_pr)
    renamed = classifications["docs/standalone-apps-briefcase.md"]
    assert (renamed.status, renamed.filter_reason, renamed.lines_added) == ("renamed", None, 7)


def test_an_added_and_a_removed_module() -> None:
    classifications, route = _engine(adapt_pull_request(*_load("pallets_click_3924")).raw_pr)
    assert classifications["src/click/_base_utils.py"].is_new_module
    removed = classifications["src/click/parser.py"]
    assert (removed.status, removed.lines_removed) == ("deleted", 533)
    assert "new module `src/click/_base_utils.py`" in route and "deleted source file `src/click/parser.py`" in route


def test_a_lockfile_without_its_patch_stays_mechanical() -> None:
    classifications, _ = _engine(adapt_pull_request(*_load("pallets_flask_6168")).raw_pr)
    lock = classifications["uv.lock"]
    assert lock.filter_reason == "lockfile/generated/vendored" and not lock.is_malformed


def test_a_source_file_without_its_patch_is_malformed_and_reviewed_in_full() -> None:
    pull, files = _load("pallets_flask_6168")
    files = copy.deepcopy(files)
    helpers = next(f for f in files if f["filename"] == "src/flask/helpers.py")
    del helpers["patch"]  # what GitHub does when a diff is too large

    classifications, route = _engine(adapt_pull_request(pull, files).raw_pr)
    assert classifications["src/flask/helpers.py"].is_malformed
    assert route.startswith("complex: ") and "malformed" in route


@pytest.mark.parametrize(
    ("path", "status", "binary"),
    [
        pytest.param("src/static/logo.PNG", "added", True, id="image anywhere, any case"),
        pytest.param("assets/font.woff2", "removed", True, id="removed font"),
        pytest.param("bin/tool.exe", "added", False, id="executable: not marked, reviewed"),
        pytest.param("lib/native.so", "added", False, id="library: not marked, reviewed"),
        pytest.param("pkg/__init__.py", "added", False, id="empty new module: not binary"),
    ],
)
def test_only_known_binary_types_get_the_binary_marker(path: str, status: str, binary: bool) -> None:
    raw = adapt_pull_request(_pull(), [_file(path, status, 0, 0)]).raw_pr
    diff = raw["changed_files"][0]["diff"]
    assert diff.startswith("Binary files ") == binary
    if not binary:
        assert diff == ""
    classifications, route = _engine(raw)
    mechanical = classifications[path].category == "mechanical"
    assert mechanical == binary
    if not binary and status == "added":
        assert route.startswith("complex: ")  # an unexplained new file gets a full review


def test_a_modified_patchless_file_without_counts_is_mechanical_by_the_engine_rule() -> None:
    # Documents existing engine behaviour (PLAN §3.1), not an adapter choice: a modified
    # file with an empty diff and no reported changes is "binary or empty", so a modified
    # native library is skipped as mechanical (it's still listed in the review). Open point
    # for the engine, reported in M1.4; an *added* one still gets a full review (above).
    raw = adapt_pull_request(_pull(), [_file("lib/native.so", "modified", 0, 0)]).raw_pr
    assert raw["changed_files"][0]["diff"] == ""
    classifications, _ = _engine(raw)
    assert classifications["lib/native.so"].filter_reason == "binary or empty"


def test_binary_marker_names_old_and_new_paths() -> None:
    files = [
        _file("a.png", "added", 0, 0),
        _file("b.png", "removed", 0, 0),
        _file("new.png", "renamed", 0, 0, previous_filename="old.png"),
    ]
    diffs = [f["diff"] for f in adapt_pull_request(_pull(), files).raw_pr["changed_files"]]
    assert diffs == [
        "Binary files /dev/null and b/a.png differ",
        "Binary files a/b.png and /dev/null differ",
        "Binary files a/old.png and b/new.png differ",
    ]


# ---------------------------------------------------------------------------
# Statuses, edge cases and errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("github", "engine"),
    [
        ("added", "added"), ("removed", "deleted"), ("modified", "modified"), ("renamed", "renamed"),
        ("copied", "added"), ("changed", "modified"), ("unchanged", "modified"),
        ("something-new", "something-new"),  # passed on: the engine maps it to modified, with a warning
    ],
)
def test_status_mapping(github: str, engine: str) -> None:
    raw = adapt_pull_request(_pull(), [_file("src/a.py", github)]).raw_pr
    assert raw["changed_files"][0]["status"] == engine


def test_missing_body_and_deleted_author_become_empty() -> None:
    raw = adapt_pull_request(_pull(body=None, user=None), [_file("a.py")]).raw_pr
    assert (raw["pr_description"], raw["author"]) == ("", "")


def test_a_file_list_cut_short_by_github_is_noted() -> None:
    adapted = adapt_pull_request(_pull(changed_files=3_500), [_file(f"f{i}.py") for i in range(3_000)])
    assert adapted.notes == (
        "GitHub listed 3,000 of the 3,500 changed files (its API lists at most 3,000); the others were not reviewed.",
    )


@pytest.mark.parametrize(
    ("pull", "files", "message"),
    [
        pytest.param(_pull(), [], "the pull request has no changed files", id="no files"),
        pytest.param(_pull(), [{"status": "added", "additions": 1, "deletions": 0}], "unexpected GitHub data: 0.filename: Field required", id="file without a name"),
        pytest.param({"title": "t"}, [_file("a.py")], "unexpected GitHub data: base: Field required; head: Field required", id="pull without refs"),
        pytest.param(_pull(), [_file("a.py", additions=-1)], "0.additions: Input should be greater than or equal to 0", id="negative count"),
    ],
)
def test_unexpected_data_is_an_adapter_error(pull: dict, files: list, message: str) -> None:
    with pytest.raises(AdapterError, match=message.replace(".", r"\.").replace("(", r"\(").replace(")", r"\)")):
        adapt_pull_request(pull, files)

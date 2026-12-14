"""AvivOps M3.4: the dry-run command, against a fake GitHub. Offline."""

from __future__ import annotations

import io
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from conftest import TEST_CLIENT_ID

from agent_workflow.schemas import PRInput
from avivops.dry_run import EXIT_ADAPTER, EXIT_GITHUB, EXIT_OK, EXIT_SETTINGS, main

FIXTURES = Path(__file__).parent / "fixtures" / "github"
PULL = json.loads((FIXTURES / "pallets_flask_6168_pull.json").read_text(encoding="utf-8"))
FILES = json.loads((FIXTURES / "pallets_flask_6168_files.json").read_text(encoding="utf-8"))
REPO, REPO_ID, NUMBER = "pallets/flask", 596892, PULL["number"]
BASE_SHA = PULL["base"]["sha"]
TREE_SHA = "e" * 40
INSTALLATION = 192455962
TOKEN = "ghs_dry_run_token_never_printed_0123456789"
ROOT = f"/repos/{REPO}"

ARGS = ["--installation-id", str(INSTALLATION), "--repo", REPO, "--repo-id", str(REPO_ID), "--pr", str(NUMBER)]

CONTEXT_FILES = {
    "AGENTS.md": "# Agents\n\nUse type hints.\n",
    "README.md": "# Flask\n\nA web framework.\n",
    "pyproject.toml": '[project]\nname = "flask"\n',
}
TREE = [
    {"path": "AGENTS.md", "type": "blob"},
    {"path": "README.md", "type": "blob"},
    {"path": "pyproject.toml", "type": "blob"},
    {"path": "src", "type": "tree"},
    {"path": "src/flask/app.py", "type": "blob"},
]


@pytest.fixture(autouse=True)
def restore_avivops_logger():
    """`main` reconfigures the `avivops` logger; put it back for the other tests."""
    logger = logging.getLogger("avivops")
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:] = saved[0]
    logger.level, logger.propagate = saved[1], saved[2]


@pytest.fixture
def env(tmp_path, rsa_pem: bytes) -> dict[str, str]:
    key = tmp_path / "app.pem"
    key.write_bytes(rsa_pem)
    return {"AVIVOPS_GITHUB_APP_CLIENT_ID": TEST_CLIENT_ID, "AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH": str(key)}


class FakeGitHub:
    def __init__(self, pull: dict | None = None, files: list | None = None, status: int = 200) -> None:
        self.pull = PULL if pull is None else pull
        self.files = FILES if files is None else files
        self.status = status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == f"/app/installations/{INSTALLATION}/access_tokens":
            expires = datetime.fromtimestamp(4_000_000_000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            return httpx.Response(201, json={"token": TOKEN, "expires_at": expires})
        if self.status != 200:
            return httpx.Response(self.status, json={"message": "nope"}, headers={"x-github-request-id": "RID9"})
        if path == f"{ROOT}/pulls/{NUMBER}":
            return httpx.Response(200, json=self.pull)
        if path == f"{ROOT}/pulls/{NUMBER}/files":
            return httpx.Response(200, json=self.files)
        if path == f"{ROOT}/git/commits/{BASE_SHA}":
            return httpx.Response(200, json={"tree": {"sha": TREE_SHA}})
        if path == f"{ROOT}/git/trees/{TREE_SHA}":
            return httpx.Response(200, json={"tree": TREE, "truncated": False})
        prefix = f"{ROOT}/contents/"
        if path.startswith(prefix) and path[len(prefix):] in CONTEXT_FILES:
            return httpx.Response(200, content=CONTEXT_FILES[path[len(prefix):]].encode())
        return httpx.Response(404, json={"message": "Not Found"})


def run(env: dict[str, str], fake: FakeGitHub, *extra: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main([*ARGS, *extra], env=env, stdout=out, stderr=err, transport=httpx.MockTransport(fake))
    return code, out.getvalue(), err.getvalue()


def test_prints_valid_prinput_and_summary(env) -> None:
    fake = FakeGitHub()
    code, out, err = run(env, fake)
    assert code == EXIT_OK
    PRInput.model_validate(json.loads(out))  # stdout is exactly the PRInput JSON
    assert f"Files:       {len(FILES)}" in err
    assert "PRInput:     valid" in err
    assert "expires 2096-" in err
    assert BASE_SHA[:12] in err
    assert TOKEN not in out + err
    assert "Context:" not in err  # only with --context


def test_reads_only(env) -> None:
    fake = FakeGitHub()
    run(env, fake, "--context")
    writes = [r for r in fake.requests if r.method != "GET"]
    assert [r.url.path for r in writes] == [f"/app/installations/{INSTALLATION}/access_tokens"]
    token_body = json.loads(writes[0].content)
    assert token_body == {"repository_ids": [REPO_ID]}


def test_context_fetched_from_base_commit(env) -> None:
    fake = FakeGitHub()
    code, out, err = run(env, fake, "--context")
    assert code == EXIT_OK
    PRInput.model_validate(json.loads(out))
    contents = [r for r in fake.requests if "/contents/" in r.url.path]
    assert [r.url.path.rsplit("/", 1)[1] for r in contents] == ["AGENTS.md", "pyproject.toml", "README.md"]
    assert all(r.url.params["ref"] == BASE_SHA for r in contents)
    assert "Tree:        5 paths" in err
    assert "Fetched:     AGENTS.md, pyproject.toml, README.md" in err
    assert "Context: AGENTS.md" in err  # the provenance line


def test_repository_mismatch_stops(env) -> None:
    code, out, err = run(env, FakeGitHub(), "--repo-id", "1")  # argparse: the last one wins
    assert code == EXIT_ADAPTER and out == ""
    assert "doesn't match" in err


def test_pr_without_files_is_adapter_error(env) -> None:
    code, out, err = run(env, FakeGitHub(files=[]))
    assert code == EXIT_ADAPTER and out == ""
    assert err.startswith("error:")


@pytest.mark.parametrize("status", [404, 403])
def test_github_error_exit_code(env, status: int) -> None:
    code, out, err = run(env, FakeGitHub(status=status))
    assert code == EXIT_GITHUB and out == ""
    assert f"HTTP {status}" in err and "RID9" in err
    assert TOKEN not in err


def test_settings_missing(tmp_path) -> None:
    code, out, err = run({}, FakeGitHub())
    assert code == EXIT_SETTINGS and out == ""
    assert "AVIVOPS_GITHUB_APP_CLIENT_ID" in err


@pytest.mark.parametrize(
    "argv",
    [[], ["--installation-id", "x", "--repo", REPO, "--repo-id", "1", "--pr", "1"],
     ["--installation-id", "1", "--repo", REPO, "--repo-id", "1", "--pr", "0"]],
)
def test_bad_arguments(env, argv: list[str]) -> None:
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, env=env, stdout=out, stderr=err, transport=httpx.MockTransport(FakeGitHub()))
    assert code == 2 and out.getvalue() == ""


def test_bad_repo_name(env) -> None:
    code, out, err = run(env, FakeGitHub(), "--repo", "not-a-repo")
    assert code == 2 and "owner/name" in err and out == ""


def test_logs_go_to_stderr_not_stdout(env) -> None:
    code, out, err = run(env, FakeGitHub(), "--verbose")
    assert code == EXIT_OK
    json.loads(out)  # stdout is still pure JSON
    assert "DEBUG avivops.github: github request" in err
    assert TOKEN not in err

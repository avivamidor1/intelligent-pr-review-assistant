"""AvivOps M8.2: policy checks on the GitHub Actions workflows in .github/workflows/. Offline.

docs/avivops/phase-1/12-m8-plan.md decisions 2, 6 and 11: CI needs no secrets and no cloud
access; every action is pinned to a full commit SHA; no permissions by default; checkout
doesn't keep the token; no `pull_request_target`; CI runs ruff on the whole repository, the
offline tests, and the container smoke test on a linux/amd64 build.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = ROOT / ".github" / "workflows"
SMOKE_TEST = ROOT / "deploy" / "smoke-test.sh"

# `owner/repo@<40-hex SHA> # vX.Y.Z`, or a local reusable workflow (`./.github/workflows/…`).
PINNED_ACTION = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"uses:\s*\S+@[0-9a-f]{40}\s+#\s*v\d+(\.\d+)*\s*$")


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


WORKFLOWS = {path.name: _load(path) for path in sorted(WORKFLOWS_DIR.glob("*.yml"))}


def _triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    # PyYAML (YAML 1.1) reads the bare key `on` as the boolean True.
    triggers = workflow.get("on", workflow.get(True))
    return triggers if isinstance(triggers, dict) else {name: None for name in triggers}


def _steps(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    return [step for job in workflow["jobs"].values() for step in job.get("steps", [])]


@pytest.fixture(scope="module")
def ci() -> dict[str, Any]:
    return WORKFLOWS["ci.yml"]


def test_ci_workflow_exists() -> None:
    assert "ci.yml" in WORKFLOWS


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_no_permissions_by_default_and_every_job_states_its_own(name: str) -> None:
    workflow = WORKFLOWS[name]
    assert workflow["permissions"] == {}
    for job_name, job in workflow["jobs"].items():
        if "uses" in job:  # a reusable-workflow call: the called workflow sets its own
            continue
        assert "permissions" in job, f"{name}: job {job_name} must state its permissions"


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_no_pull_request_target(name: str) -> None:
    assert "pull_request_target" not in _triggers(WORKFLOWS[name])


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_actions_are_pinned_to_a_commit_sha_with_the_version_noted(name: str) -> None:
    for step in _steps(WORKFLOWS[name]):
        if "uses" in step:
            assert PINNED_ACTION.fullmatch(step["uses"]), f"{name}: pin {step['uses']} to a full SHA"
    text = (WORKFLOWS_DIR / name).read_text(encoding="utf-8")
    for line in text.splitlines():
        if re.search(r"uses:\s*[\w.-]+/[\w./-]+@", line):
            assert VERSION_COMMENT.search(line), f"{name}: add '# vX.Y.Z' after the SHA: {line.strip()}"


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_checkout_keeps_no_credentials(name: str) -> None:
    for step in _steps(WORKFLOWS[name]):
        if step.get("uses", "").startswith("actions/checkout@"):
            assert step.get("with", {}).get("persist-credentials") is False


def test_ci_runs_on_pull_requests_and_can_be_called(ci: dict[str, Any]) -> None:
    triggers = _triggers(ci)
    assert set(triggers) == {"pull_request", "workflow_dispatch", "workflow_call"}
    assert triggers["pull_request"] == {"branches": ["main"]}


def test_ci_needs_no_secrets_and_only_reads_the_repository(ci: dict[str, Any]) -> None:
    text = (WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8")
    assert "secrets." not in text and "vars." not in text
    assert "id-token" not in text
    for job in ci["jobs"].values():
        assert job["permissions"] == {"contents": "read"}
    # Nothing that could make a paid call or reach the cloud.
    for word in ("ANTHROPIC_API_KEY", "JEV_API_KEY", "LANGFUSE_", "gcloud", "kubectl", "docker push"):
        assert word not in text


def test_ci_lints_the_whole_repository_and_runs_the_tests(ci: dict[str, Any]) -> None:
    runs = [step.get("run", "") for step in ci["jobs"]["lint-test"]["steps"]]
    assert "uv sync --frozen" in runs
    assert "uv run ruff check ." in runs
    assert any(run.startswith("uv run pytest") for run in runs)


def test_ci_uses_the_dockerfiles_uv_version(ci: dict[str, Any]) -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    docker_uv = re.search(r"ghcr\.io/astral-sh/uv:(\d+\.\d+\.\d+)", dockerfile)
    assert docker_uv
    setup_uv = [s for s in ci["jobs"]["lint-test"]["steps"] if s.get("uses", "").startswith("astral-sh/setup-uv@")]
    assert len(setup_uv) == 1 and setup_uv[0]["with"]["version"] == docker_uv.group(1)


def test_ci_builds_for_amd64_and_runs_the_smoke_test(ci: dict[str, Any]) -> None:
    runs = [step.get("run", "") for step in ci["jobs"]["image"]["steps"]]
    build = [run for run in runs if run.startswith("docker build")]
    assert len(build) == 1 and "--platform linux/amd64" in build[0]
    tag = build[0].split("-t ")[1].split()[0]
    assert f"deploy/smoke-test.sh {tag}" in runs


def test_smoke_test_is_executable_and_strict() -> None:
    assert os.access(SMOKE_TEST, os.X_OK)
    text = SMOKE_TEST.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    # The same hardening as the GKE pod spec, and the secrets as read-only files.
    for flag in ("--read-only", "--cap-drop ALL", "--security-opt no-new-privileges", ":/run/secrets/avivops:ro"):
        assert flag in text
    assert "trap cleanup EXIT" in text


# --- M8.3: base images pinned by digest, Dependabot updates -------------------------------------

DEPENDABOT = ROOT / ".github" / "dependabot.yml"
PINNED_FROM = re.compile(r"^FROM\s+(\S+?):([\w.-]+)@sha256:[0-9a-f]{64}\s+AS\s+\S+$")


def _from_lines() -> list[str]:
    lines = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.startswith("FROM ")]


def test_external_base_images_are_pinned_by_tag_and_digest() -> None:
    stages = set()
    for line in _from_lines():
        name = line.split()[1]
        if name in stages:  # a stage built on an earlier, already pinned stage
            continue
        assert PINNED_FROM.fullmatch(line), f"pin by tag and digest: {line}"
        stages.add(line.split()[-1])
    assert {"python-base", "uv"} <= stages


def test_no_variable_from_lines() -> None:
    # Dependabot reads literal FROM lines; an ARG-named image would silently stop being updated.
    assert all("$" not in line for line in _from_lines())


def test_dependabot_updates_docker_and_actions_only() -> None:
    config = yaml.safe_load(DEPENDABOT.read_text(encoding="utf-8"))
    assert config["version"] == 2
    ecosystems = {update["package-ecosystem"]: update for update in config["updates"]}
    assert set(ecosystems) == {"docker", "github-actions"}  # Python dependencies stay manual
    for update in ecosystems.values():
        assert update["directory"] == "/" and update["schedule"]["interval"] == "weekly"
    ignored = {rule["dependency-name"]: rule["update-types"] for rule in ecosystems["docker"]["ignore"]}
    assert set(ignored["python"]) == {"version-update:semver-major", "version-update:semver-minor"}

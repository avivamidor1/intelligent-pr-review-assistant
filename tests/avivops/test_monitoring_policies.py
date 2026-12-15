"""AvivOps M10.2: policy checks on the Cloud Monitoring alert policies in deploy/monitoring/. Offline.

docs/avivops/phase-1/14-m10-plan.md, decisions 1-2: three policies, created by hand from these
files (the notification channel is added at creation, so it's never committed):
- avivops-error-logged: a log-match alert on any ERROR from the avivops container, rate-limited;
- avivops-container-restarts: the container's restart count rises within 15 minutes;
- avivops-left-running: the container has been up for more than 3 hours (the LB is up too).
Each is scoped to cluster, namespace and container `avivops`, and closes when the pod is gone.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

MONITORING_DIR = Path(__file__).resolve().parents[2] / "deploy" / "monitoring"
EXPECTED = {"avivops-error-logged", "avivops-container-restarts", "avivops-left-running"}
SCOPE = (
    'resource.type="k8s_container"',
    'resource.labels.cluster_name="avivops"',
    'resource.labels.namespace_name="avivops"',
    'resource.labels.container_name="avivops"',
)
RUNBOOK = "docs/avivops/phase-1/runbook.md"


def _seconds(value: str) -> int:
    match = re.fullmatch(r"(\d+)s", value)
    assert match, f"not a duration in seconds: {value!r}"
    return int(match.group(1))


def _policies() -> dict[str, dict[str, Any]]:
    policies = {}
    for path in sorted(MONITORING_DIR.glob("alert-*.json")):
        policy = json.loads(path.read_text(encoding="utf-8"))
        assert path.stem == f"alert-{policy['displayName'].removeprefix('avivops-')}", path.name
        policies[policy["displayName"]] = policy
    return policies


POLICIES = _policies()


def _condition(name: str) -> dict[str, Any]:
    conditions = POLICIES[name]["conditions"]
    assert len(conditions) == 1
    return conditions[0]


def test_exactly_the_three_planned_policies() -> None:
    assert set(POLICIES) == EXPECTED
    assert sorted(p.name for p in MONITORING_DIR.iterdir()) == sorted(f"alert-{n[8:]}.json" for n in EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_policy_is_enabled_documented_and_has_no_channel(name: str) -> None:
    policy = POLICIES[name]
    assert policy["enabled"] is True
    assert policy["combiner"] == "OR"
    assert policy["severity"] in {"ERROR", "WARNING"}
    assert policy["documentation"]["mimeType"] == "text/markdown"
    assert RUNBOOK in policy["documentation"]["content"]
    # The email channel is attached when the policy is created; its ID and address stay out of git.
    assert "notificationChannels" not in policy
    assert _seconds(policy["alertStrategy"]["autoClose"]) >= 1800  # the API's minimum


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_no_project_ids_addresses_or_secrets(name: str) -> None:
    text = (MONITORING_DIR / f"alert-{name.removeprefix('avivops-')}.json").read_text(encoding="utf-8")
    assert not re.search(r"@|notificationChannels/|projects/|aviv-517610|sk-ant-|ghp_|github_pat_", text)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_filter_is_scoped_to_the_avivops_container(name: str) -> None:
    condition = _condition(name)
    body = condition.get("conditionMatchedLog") or condition.get("conditionThreshold")
    clauses = [c.strip() for c in body["filter"].split(" AND ")]
    for scope in SCOPE:
        assert scope in clauses, scope
    assert " OR " not in body["filter"]  # an OR would widen the scope beyond the container


def test_error_logged_is_a_rate_limited_log_match_on_error() -> None:
    policy = POLICIES["avivops-error-logged"]
    condition = _condition("avivops-error-logged")
    assert set(condition) == {"displayName", "conditionMatchedLog"}
    assert "severity>=ERROR" in condition["conditionMatchedLog"]["filter"].split(" AND ")
    assert "labelExtractors" not in condition["conditionMatchedLog"]  # nothing from the entry is copied
    assert _seconds(policy["alertStrategy"]["notificationRateLimit"]["period"]) == 1800
    assert _seconds(policy["alertStrategy"]["autoClose"]) == 86400


@pytest.mark.parametrize(
    ("name", "metric", "aligner", "threshold", "period"),
    [
        ("avivops-container-restarts", "kubernetes.io/container/restart_count", "ALIGN_DELTA", 0, 900),
        ("avivops-left-running", "kubernetes.io/container/uptime", "ALIGN_MAX", 3 * 3600, 300),
    ],
)
def test_metric_policies(name: str, metric: str, aligner: str, threshold: int, period: int) -> None:
    threshold_condition = _condition(name)["conditionThreshold"]
    assert f'metric.type="{metric}"' in threshold_condition["filter"].split(" AND ")
    [aggregation] = threshold_condition["aggregations"]
    assert aggregation["perSeriesAligner"] == aligner
    assert _seconds(aggregation["alignmentPeriod"]) == period
    assert threshold_condition["comparison"] == "COMPARISON_GT"
    assert threshold_condition["thresholdValue"] == threshold
    assert threshold_condition["trigger"] == {"count": 1}
    # Paused = no pod = no data: the incident must close instead of repeating the last value.
    assert threshold_condition["evaluationMissingData"] == "EVALUATION_MISSING_DATA_INACTIVE"
    # The API accepts only whole minutes, and evaluationMissingData needs at least 60 s (M10.3:
    # "0s" was rejected with INVALID_ARGUMENT when the policy was created).
    duration = _seconds(threshold_condition["duration"])
    assert duration % 60 == 0
    assert duration >= 60
    # Free GKE system metrics only: no user-defined (billable) log-based metric.
    assert not threshold_condition["filter"].count("logging.googleapis.com/user/")

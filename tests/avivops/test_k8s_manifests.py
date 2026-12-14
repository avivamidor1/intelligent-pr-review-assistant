"""AvivOps M6.4: policy checks on the Kubernetes manifests in deploy/k8s/. Offline.

docs/avivops/phase-1/10-m6-plan.md ("The manifests") and architecture D3, D7, D9, D13, §7:
one replica that's never doubled, a non-root read-only container, probes on /healthz,
a grace period above the drain, and secrets only as files from Secret Manager, never in YAML.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from avivops.settings import DEFAULT_DRAIN_TIMEOUT_S

K8S_DIR = Path(__file__).resolve().parents[2] / "deploy" / "k8s"
NAMESPACE = "avivops"
SECRETS_DIR = "/run/secrets/avivops"
REGISTRY = "us-central1-docker.pkg.dev/aviv-517610/avivops/avivops"
SECRET_NAMES = {"github-webhook-secret", "github-app-private-key", "anthropic-api-key"}

# Variables that must never be set in the pod spec: secret values (the *_FILE forms are used
# instead) and the optional services that stay off in production (D13).
FORBIDDEN_ENV = re.compile(r"^(JEV_.*|LANGFUSE_.*|ANTHROPIC_API_KEY|AVIVOPS_WEBHOOK_SECRET)$")
# Values that look like secret material, wherever they appear in a manifest.
SECRET_PATTERNS = re.compile(r"sk-ant-|-----BEGIN|ghs_|ghp_|github_pat_|PRIVATE KEY")


def _load() -> list[tuple[str, dict[str, Any]]]:
    docs = []
    for path in sorted(K8S_DIR.glob("*.yaml")):
        for doc in yaml.safe_load_all(path.read_text()):
            if doc:
                docs.append((path.name, doc))
    return docs


DOCS = _load()


def _one(kind: str) -> dict[str, Any]:
    found = [doc for _, doc in DOCS if doc["kind"] == kind]
    assert len(found) == 1, f"expected one {kind}, found {len(found)}"
    return found[0]


@pytest.fixture(scope="module")
def pod() -> dict[str, Any]:
    return _one("Deployment")["spec"]["template"]["spec"]


@pytest.fixture(scope="module")
def container(pod: dict[str, Any]) -> dict[str, Any]:
    assert len(pod["containers"]) == 1
    return pod["containers"][0]


@pytest.fixture(scope="module")
def env(container: dict[str, Any]) -> dict[str, Any]:
    return {item["name"]: item for item in container.get("env", [])}


def test_the_expected_objects_exist_in_apply_order() -> None:
    kinds = [(name, doc["kind"]) for name, doc in DOCS]
    assert kinds == [
        ("00-namespace.yaml", "Namespace"),
        ("10-serviceaccount.yaml", "ServiceAccount"),
        ("20-secretproviderclass.yaml", "SecretProviderClass"),
        ("30-deployment.yaml", "Deployment"),
        ("40-service.yaml", "Service"),
    ]


def test_everything_is_in_the_avivops_namespace() -> None:
    assert _one("Namespace")["metadata"]["name"] == NAMESPACE
    for name, doc in DOCS:
        if doc["kind"] != "Namespace":
            assert doc["metadata"]["namespace"] == NAMESPACE, name


def _keys(node: Any) -> set[str]:
    if isinstance(node, dict):
        return set(node).union(*(_keys(value) for value in node.values()))
    if isinstance(node, list):
        return set().union(*(_keys(item) for item in node))
    return set()


def test_no_secret_objects_or_values_anywhere() -> None:
    assert all(doc["kind"] != "Secret" for _, doc in DOCS)
    for name, doc in DOCS:
        # No Kubernetes Secret is referenced, as an env value, envFrom or volume.
        assert not _keys(doc) & {"secretKeyRef", "secretRef", "secret", "envFrom"}, name
    for path in K8S_DIR.glob("*.yaml"):
        assert not SECRET_PATTERNS.search(path.read_text()), path.name


def test_exactly_one_replica_never_two_at_once() -> None:
    spec = _one("Deployment")["spec"]
    assert spec["replicas"] == 1
    assert spec["strategy"]["type"] == "Recreate"  # D3: dedupe and coalescing are in memory


def test_grace_period_covers_the_drain(pod: dict[str, Any]) -> None:
    assert pod["terminationGracePeriodSeconds"] > DEFAULT_DRAIN_TIMEOUT_S


def test_pod_runs_as_the_image_user(pod: dict[str, Any]) -> None:
    ctx = pod["securityContext"]
    assert ctx["runAsNonRoot"] is True
    assert (ctx["runAsUser"], ctx["runAsGroup"], ctx["fsGroup"]) == (10001, 10001, 10001)
    assert ctx["seccompProfile"]["type"] == "RuntimeDefault"
    assert pod["serviceAccountName"] == "avivops"
    assert pod["automountServiceAccountToken"] is False
    assert pod["enableServiceLinks"] is False


def test_container_is_locked_down(container: dict[str, Any]) -> None:
    ctx = container["securityContext"]
    assert ctx["readOnlyRootFilesystem"] is True
    assert ctx["allowPrivilegeEscalation"] is False
    assert ctx["capabilities"]["drop"] == ["ALL"]
    assert "add" not in ctx["capabilities"]
    assert "privileged" not in ctx


def test_image_comes_from_artifact_registry_with_a_fixed_tag(container: dict[str, Any]) -> None:
    repository, _, tag = container["image"].rpartition(":")
    assert repository == REGISTRY
    assert re.fullmatch(r"[0-9a-f]{7,40}", tag), "tag the image with a commit SHA, never latest"


def test_probes_use_healthz_on_the_service_port(container: dict[str, Any]) -> None:
    assert container["ports"] == [{"name": "http", "containerPort": 8080}]
    for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
        assert container[probe]["httpGet"] == {"path": "/healthz", "port": "http"}, probe


def test_resources_are_requested_and_memory_is_capped(container: dict[str, Any]) -> None:
    resources = container["resources"]
    assert set(resources["requests"]) == {"cpu", "memory"}
    assert resources["limits"] == {"memory": resources["requests"]["memory"]}


def test_secret_volume_is_the_read_only_secret_manager_mount(pod, container) -> None:
    (volume,) = pod["volumes"]
    assert volume["csi"]["driver"] == "secrets-store-gke.csi.k8s.io"
    assert volume["csi"]["readOnly"] is True
    assert volume["csi"]["volumeAttributes"]["secretProviderClass"] == (
        _one("SecretProviderClass")["metadata"]["name"]
    )
    (mount,) = container["volumeMounts"]
    assert (mount["name"], mount["mountPath"], mount["readOnly"]) == (
        volume["name"],
        SECRETS_DIR,
        True,
    )


def test_secrets_are_read_from_files_in_the_mount(env: dict[str, Any]) -> None:
    spc = _one("SecretProviderClass")
    files = {entry["path"] for entry in yaml.safe_load(spc["spec"]["parameters"]["secrets"])}
    for name in ("AVIVOPS_WEBHOOK_SECRET_FILE", "AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH", "ANTHROPIC_API_KEY_FILE"):
        value = env[name]["value"]
        directory, _, filename = value.rpartition("/")
        assert directory == SECRETS_DIR, name
        assert filename in files, name


def test_no_forbidden_variables(env: dict[str, Any]) -> None:
    assert not [name for name in env if FORBIDDEN_ENV.match(name)]
    assert all(set(item) == {"name", "value"} for item in env.values()), "plain values only"


def test_required_plain_settings_are_set(env: dict[str, Any]) -> None:
    assert re.fullmatch(r"Iv[0-9A-Za-z._-]+", env["AVIVOPS_GITHUB_APP_CLIENT_ID"]["value"])
    ids = env["AVIVOPS_ALLOWED_ACCOUNT_IDS"]["value"].split(",")
    assert ids and all(part.strip().isdigit() for part in ids)


def test_secret_provider_class_names_exactly_the_three_secrets() -> None:
    spc = _one("SecretProviderClass")
    assert spc["spec"]["provider"] == "gke"
    entries = yaml.safe_load(spc["spec"]["parameters"]["secrets"])
    pattern = re.compile(r"projects/aviv-517610/secrets/([a-z0-9-]+)/versions/latest")
    names = set()
    for entry in entries:
        match = pattern.fullmatch(entry["resourceName"])
        assert match, entry["resourceName"]
        names.add(match.group(1))
    assert names == SECRET_NAMES
    assert len({entry["path"] for entry in entries}) == len(entries)


def test_service_targets_the_pod_port() -> None:
    service = _one("Service")
    assert service["spec"]["type"] == "ClusterIP"
    assert service["spec"]["selector"] == _one("Deployment")["spec"]["selector"]["matchLabels"]
    assert service["spec"]["ports"] == [{"name": "http", "port": 80, "targetPort": "http"}]
    template_labels = _one("Deployment")["spec"]["template"]["metadata"]["labels"]
    assert service["spec"]["selector"].items() <= template_labels.items()

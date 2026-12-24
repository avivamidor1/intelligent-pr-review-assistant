"""AvivOps M15.2: policy checks on the rendered Helm chart in deploy/helm/. Offline.

The policies of M6.4 and M7.3 (formerly on plain manifests), now on `helm template` output, for
`live: true` and `live: false` (docs/avivops/phase-2/09-m15-plan.md decisions 3-6).

docs/avivops/phase-1/10-m6-plan.md ("The manifests") and architecture D3, D7, D9, D13, §7:
at most one replica that's never doubled, a non-root read-only container, probes on /healthz,
a grace period above the drain, and secrets only as files from Secret Manager, never in YAML.

docs/avivops/phase-1/11-m7-plan.md ("The manifests (M7.3)") and architecture D8: the Ingress on
the reserved IP with the managed certificate for one host, the HTTP→HTTPS redirect, the LB
health check on the probes' path and port, and trusted proxy headers without "*".

Last section (M15.3, decision 7): the names the chart shares with Terraform and the workflows.

Helm is required: without it these tests fail, they never skip.
"""

from __future__ import annotations

import copy
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_infra_policy import PRODUCTION, _attr, _locals, _ref, _resource, _set_local

from avivops.settings import DEFAULT_DRAIN_TIMEOUT_S

ROOT = Path(__file__).resolve().parents[2]
HELM_DIR = ROOT / "deploy" / "helm"
CHART = HELM_DIR / "avivops"
PRODUCTION_VALUES = HELM_DIR / "values-production.yaml"
HELM_VERSION = "v4.3.3"  # the same in ci.yml (test_workflows.py) and on the laptop

NAMESPACE = "avivops"
TAG = "0123456789ab"
SECRETS_DIR = "/run/secrets/avivops"
REGISTRY = "us-central1-docker.pkg.dev/aviv-517610/avivops/avivops"
SECRET_NAMES = {"github-webhook-secret", "github-app-private-key", "anthropic-api-key"}
HOST = "api.avivops.com"
STATIC_IP_NAME = "avivops-ip"
STATIC_IP = "34.117.122.90"
GFE_RANGES = {"35.191.0.0/16", "130.211.0.0/22"}  # Google Front Ends → backends (M7 plan)

ALWAYS = {
    "ServiceAccount",
    "SecretProviderClass",
    "Deployment",
    "BackendConfig",
    "Service",
    "ManagedCertificate",
    "FrontendConfig",
}

# Variables that must never be set in the pod spec: secret values (the *_FILE forms are used
# instead) and the optional services that stay off in production (D13).
FORBIDDEN_ENV = re.compile(r"^(JEV_.*|LANGFUSE_.*|ANTHROPIC_API_KEY|AVIVOPS_WEBHOOK_SECRET)$")
# Values that look like secret material, wherever they appear in the chart.
SECRET_PATTERNS = re.compile(r"sk-ant-|-----BEGIN|ghs_|ghp_|github_pat_|PRIVATE KEY")

Objects = dict[str, dict[str, Any]]  # by kind: the chart has one object of each


def _helm(*args: str) -> subprocess.CompletedProcess[str]:
    if shutil.which("helm") is None:
        pytest.fail(f"Helm {HELM_VERSION} is required to test the chart (brew install helm)")
    # No HELM_* overrides from the shell, and no way to reach a cluster.
    env = {key: value for key, value in os.environ.items() if not key.startswith("HELM_")}
    env["KUBECONFIG"] = os.devnull
    return subprocess.run(["helm", *args], capture_output=True, text=True, env=env, timeout=60)


def _template(*args: str) -> subprocess.CompletedProcess[str]:
    return _helm("template", "avivops", str(CHART), "-n", NAMESPACE, "-f", str(PRODUCTION_VALUES), *args)


def _render(live: bool, tag: str = TAG) -> Objects:
    result = _template("--set-string", f"image.tag={tag}", "--set", f"live={str(live).lower()}")
    assert result.returncode == 0, result.stderr
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    objects = {doc["kind"]: doc for doc in docs}
    assert len(objects) == len(docs), "expected one object of each kind"
    return objects


@pytest.fixture(scope="module")
def live() -> Objects:
    return _render(live=True)


@pytest.fixture(scope="module")
def paused() -> Objects:
    return _render(live=False)


@pytest.fixture(scope="module", params=["live", "paused"])
def objects(request: pytest.FixtureRequest) -> Objects:
    """Every policy that takes this fixture is checked on both renderings."""
    return request.getfixturevalue(request.param)


@pytest.fixture(scope="module")
def pod(objects: Objects) -> dict[str, Any]:
    return objects["Deployment"]["spec"]["template"]["spec"]


@pytest.fixture(scope="module")
def container(pod: dict[str, Any]) -> dict[str, Any]:
    assert len(pod["containers"]) == 1
    return pod["containers"][0]


@pytest.fixture(scope="module")
def env(container: dict[str, Any]) -> dict[str, Any]:
    return {item["name"]: item for item in container.get("env", [])}


# --- The chart itself: Helm version, lint, values, live and paused -----------------------------


def test_the_local_helm_is_the_pinned_version() -> None:
    result = _helm("version", "--template", "{{.Version}}")
    assert result.stdout.strip() == HELM_VERSION


@pytest.mark.parametrize("live_value", ["true", "false"])
def test_strict_lint_passes(live_value: str) -> None:
    result = _helm(
        "lint", "--strict", str(CHART), "-f", str(PRODUCTION_VALUES),
        "--set-string", f"image.tag={TAG}", "--set", f"live={live_value}",
    )  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_expected_objects_are_rendered(live: Objects, paused: Objects) -> None:
    assert set(paused) == ALWAYS
    assert set(live) == ALWAYS | {"Ingress"}


def test_live_changes_only_the_replicas_and_the_ingress(live: Objects, paused: Objects) -> None:
    assert live["Deployment"]["spec"]["replicas"] == 1
    assert paused["Deployment"]["spec"]["replicas"] == 0
    expected = copy.deepcopy(live)
    del expected["Ingress"]
    expected["Deployment"]["spec"]["replicas"] = 0
    assert paused == expected


def test_paused_is_the_default() -> None:
    assert yaml.safe_load((CHART / "values.yaml").read_text())["live"] is False


def test_helm_never_deletes_the_certificate_and_only_the_certificate(objects: Objects) -> None:
    kept = {
        kind
        for kind, doc in objects.items()
        if "helm.sh/resource-policy" in doc["metadata"].get("annotations", {})
    }
    assert kept == {"ManagedCertificate"}
    annotations = objects["ManagedCertificate"]["metadata"]["annotations"]
    assert annotations["helm.sh/resource-policy"] == "keep"


GOOD_TAG = ["--set-string", f"image.tag={TAG}"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        pytest.param([], "missing property 'tag'", id="no tag"),
        pytest.param(["--set-string", "image.tag=latest"], "at '/image/tag'", id="latest"),
        # Why M16 must pass the tag with --set-string (F5).
        pytest.param(["--set", "image.tag=123456789012"], "at '/image/tag'", id="numeric tag"),
        # As a string, "false" is true in a template: it would start the load balancer (F2).
        pytest.param([*GOOD_TAG, "--set-string", "live=false"], "at '/live'", id="live as a string"),
        pytest.param(
            [*GOOD_TAG, "--set", "allowedAccountIds=244378688"], "at '/allowedAccountIds'", id="numeric ID"
        ),
        pytest.param([*GOOD_TAG, "--set", "lvie=true"], "'lvie' not allowed", id="misspelled key"),
        pytest.param(
            [*GOOD_TAG, "--set-string", "forwardedAllowIps=*"], "at '/forwardedAllowIps'", id="any proxy"
        ),
        pytest.param([*GOOD_TAG, "--set", "logLevel=TRACE"], "at '/logLevel'", id="unknown log level"),
        pytest.param([*GOOD_TAG, "--set", "host=null"], "at '/host'", id="no host"),
    ],
)
def test_bad_values_do_not_render(args: list[str], message: str) -> None:
    result = _template(*args)
    assert result.returncode != 0
    assert result.stdout == ""
    assert message in result.stderr


def test_no_values_file_sets_an_image_tag() -> None:
    for path in (PRODUCTION_VALUES, CHART / "values.yaml"):
        assert "tag" not in yaml.safe_load(path.read_text()).get("image", {}), path.name


# --- M6.4: namespace, secrets, pod and container, Service ---------------------------------------


def test_everything_is_in_the_avivops_namespace(objects: Objects) -> None:
    for kind, doc in objects.items():
        assert doc["metadata"]["namespace"] == NAMESPACE, kind


def _keys(node: Any) -> set[str]:
    if isinstance(node, dict):
        return set(node).union(*(_keys(value) for value in node.values()))
    if isinstance(node, list):
        return set().union(*(_keys(item) for item in node))
    return set()


def test_no_secret_objects_or_references(objects: Objects) -> None:
    assert "Secret" not in objects
    for kind, doc in objects.items():
        # No Kubernetes Secret is referenced, as an env value, envFrom or volume.
        assert not _keys(doc) & {"secretKeyRef", "secretRef", "secret", "envFrom"}, kind


def test_no_secret_looking_text_in_the_chart_files() -> None:
    files = [path for path in HELM_DIR.rglob("*") if path.is_file() and path.name != ".DS_Store"]
    assert PRODUCTION_VALUES in files
    for path in files:
        assert not SECRET_PATTERNS.search(path.read_text(encoding="utf-8")), path.name


def test_never_two_replicas_at_once(objects: Objects) -> None:
    spec = objects["Deployment"]["spec"]
    assert spec["replicas"] in (0, 1)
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


def test_image_is_the_artifact_registry_path_with_the_passed_tag(container: dict[str, Any]) -> None:
    repository, _, tag = container["image"].rpartition(":")
    assert repository == REGISTRY
    assert tag == TAG


def test_probes_use_healthz_on_the_service_port(container: dict[str, Any]) -> None:
    assert container["ports"] == [{"name": "http", "containerPort": 8080}]
    for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
        assert container[probe]["httpGet"] == {"path": "/healthz", "port": "http"}, probe


def test_resources_are_requested_and_memory_is_capped(container: dict[str, Any]) -> None:
    resources = container["resources"]
    assert set(resources["requests"]) == {"cpu", "memory"}
    assert resources["limits"] == {"memory": resources["requests"]["memory"]}


def test_secret_volume_is_the_read_only_secret_manager_mount(objects: Objects, pod, container) -> None:
    (volume,) = pod["volumes"]
    assert volume["csi"]["driver"] == "secrets-store-gke.csi.k8s.io"
    assert volume["csi"]["readOnly"] is True
    assert volume["csi"]["volumeAttributes"]["secretProviderClass"] == (
        objects["SecretProviderClass"]["metadata"]["name"]
    )
    (mount,) = container["volumeMounts"]
    assert (mount["name"], mount["mountPath"], mount["readOnly"]) == (
        volume["name"],
        SECRETS_DIR,
        True,
    )


def test_secrets_are_read_from_files_in_the_mount(objects: Objects, env: dict[str, Any]) -> None:
    spc = objects["SecretProviderClass"]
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


def test_secret_provider_class_names_exactly_the_three_secrets(objects: Objects) -> None:
    spc = objects["SecretProviderClass"]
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


def test_service_targets_the_pod_port(objects: Objects) -> None:
    service = objects["Service"]
    assert service["spec"]["type"] == "ClusterIP"
    assert service["spec"]["selector"] == objects["Deployment"]["spec"]["selector"]["matchLabels"]
    assert service["spec"]["ports"] == [{"name": "http", "port": 80, "targetPort": "http"}]
    template_labels = objects["Deployment"]["spec"]["template"]["metadata"]["labels"]
    assert service["spec"]["selector"].items() <= template_labels.items()


# --- M7.3: Ingress, certificate, redirect, health check, proxy headers -------------------------


def test_service_uses_negs_and_the_backend_config(objects: Objects) -> None:
    annotations = objects["Service"]["metadata"]["annotations"]
    # Exactly the string GKE itself sets (M7.3): Google says not to change it once applied.
    assert annotations["cloud.google.com/neg"] == '{"ingress":true}'
    assert yaml.safe_load(annotations["cloud.google.com/backend-config"]) == {
        "default": objects["BackendConfig"]["metadata"]["name"]
    }


def test_lb_health_check_matches_the_readiness_probe(objects: Objects, container: dict[str, Any]) -> None:
    check = objects["BackendConfig"]["spec"]["healthCheck"]
    assert check["type"] == "HTTP"
    assert check["requestPath"] == container["readinessProbe"]["httpGet"]["path"]
    assert check["port"] == container["ports"][0]["containerPort"]  # NEGs: the pod's port
    assert check["timeoutSec"] <= check["checkIntervalSec"]


def test_ingress_is_gce_on_the_reserved_ip_with_cert_and_redirect(live: Objects) -> None:
    ingress = live["Ingress"]
    annotations = ingress["metadata"]["annotations"]
    assert annotations["kubernetes.io/ingress.class"] == "gce"
    assert "ingressClassName" not in ingress["spec"]  # not supported with managed certs
    assert annotations["kubernetes.io/ingress.global-static-ip-name"] == STATIC_IP_NAME
    assert annotations["networking.gke.io/managed-certificates"] == (
        live["ManagedCertificate"]["metadata"]["name"]
    )
    assert annotations["networking.gke.io/v1beta1.FrontendConfig"] == (
        live["FrontendConfig"]["metadata"]["name"]
    )
    # The redirect needs HTTP on, and a managed certificate can't start with HTTP off.
    assert "kubernetes.io/ingress.allow-http" not in annotations


def test_ingress_routes_only_the_public_host_to_the_service(live: Objects) -> None:
    spec = live["Ingress"]["spec"]
    assert "defaultBackend" not in spec  # other hosts and the bare IP get GKE's 404
    assert "tls" not in spec  # the certificate comes from the ManagedCertificate
    (rule,) = spec["rules"]
    assert rule["host"] == HOST
    (path,) = rule["http"]["paths"]
    assert (path["path"], path["pathType"]) == ("/", "Prefix")
    service = live["Service"]
    backend = path["backend"]["service"]
    assert backend["name"] == service["metadata"]["name"]
    # The BackendConfig only applies to a Service port the Ingress references.
    assert backend["port"]["name"] in {port["name"] for port in service["spec"]["ports"]}


def test_certificate_covers_exactly_the_public_host(objects: Objects) -> None:
    assert objects["ManagedCertificate"]["spec"]["domains"] == [HOST]


def test_http_redirects_to_https_keeping_the_method(objects: Objects) -> None:
    redirect = objects["FrontendConfig"]["spec"]["redirectToHttps"]
    assert redirect == {"enabled": True, "responseCodeName": "PERMANENT_REDIRECT"}


def test_trusted_proxies_are_google_front_ends_and_our_lb_only(env: dict[str, Any]) -> None:
    trusted = [part.strip() for part in env["FORWARDED_ALLOW_IPS"]["value"].split(",")]
    assert "*" not in trusted  # "*" makes Uvicorn take the leftmost, forgeable entry
    assert set(trusted) == GFE_RANGES | {STATIC_IP}
    assert len(trusted) == len(set(trusted))


# --- M15.3: names shared with Terraform and the workflows (decision 7) --------------------------
#
# Read from the .tf text, terraform.tfvars and the workflows, so a one-sided rename fails here.
# Not checkable offline: the IP address in forwardedAllowIps, which Google allocates (04 §6).


@pytest.fixture(scope="module")
def values() -> dict[str, Any]:
    return yaml.safe_load(PRODUCTION_VALUES.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def tfvars() -> dict[str, str]:
    text = (PRODUCTION / "terraform.tfvars").read_text(encoding="utf-8")
    return dict(re.findall(r'^(\w+)\s*=\s*"([^"]*)"', text, re.MULTILINE))


def _workflow_env(name: str) -> dict[str, str]:
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))["env"]


def test_project_matches_terraform(values: dict[str, Any], tfvars: dict[str, str]) -> None:
    assert values["projectId"] == tfvars["project_id"]


def test_static_ip_name_matches_terraform(values: dict[str, Any]) -> None:
    address = _resource("google_compute_global_address", "avivops", PRODUCTION)
    assert values["staticIpName"] == _attr(address.body, "name")


def test_secret_names_match_terraform(values: dict[str, Any]) -> None:
    names = list(values["secrets"].values())
    assert sorted(names) == sorted(_set_local("secrets"))


def test_terraform_grants_the_secrets_to_the_pods_service_account(
    objects: Objects, pod: dict[str, Any], tfvars: dict[str, str]
) -> None:
    principal = re.search(r'^\s*workload_principal\s*=\s*"([^"]+)"', _locals(PRODUCTION), re.MULTILINE)
    assert principal
    account = objects["ServiceAccount"]["metadata"]
    assert pod["serviceAccountName"] == account["name"]
    resolved = principal.group(1).replace("${var.project_id}", tfvars["project_id"])
    assert resolved.endswith(
        f"/workloadIdentityPools/{tfvars['project_id']}.svc.id.goog"
        f"/subject/ns/{account['namespace']}/sa/{account['name']}"
    )


def test_image_repository_matches_terraform_and_the_deploy(values: dict[str, Any], tfvars: dict[str, str]) -> None:
    registry = _resource("google_artifact_registry_repository", "avivops", PRODUCTION).body
    assert (_ref(registry, "project"), _ref(registry, "location")) == ("var.project_id", "var.region")
    repository = values["image"]["repository"]
    path = f"{tfvars['region']}-docker.pkg.dev/{tfvars['project_id']}/{_attr(registry, 'repository_id')}"
    assert repository.rpartition("/")[0] == path
    assert repository == _workflow_env("deploy.yml")["IMAGE_REPO"]


def test_host_matches_the_dns_record_and_the_workflows(values: dict[str, Any]) -> None:
    record = _attr(_resource("google_dns_record_set", "api", PRODUCTION).body, "name")
    # The zone's domain isn't in the code (a data source), so only the first label is compared.
    assert record and record.partition(".")[0] == values["host"].partition(".")[0]
    for workflow in ("deploy.yml", "e2e.yml"):
        assert _workflow_env(workflow)["AVIVOPS_URL"] == f"https://{values['host']}", workflow


def test_client_id_matches_the_app_the_e2e_checks(values: dict[str, Any]) -> None:
    assert values["githubAppClientId"] == _workflow_env("e2e.yml")["E2E_APP_CLIENT_ID"]

"""AvivOps M12.3 / M13.4: policy checks on the Terraform code in infra/. Offline, on the .tf text.

Both roots (02 D15-D18): pinned Terraform and provider versions, the lock file, the GCS backend
prefix, and no authoritative IAM, service-account keys or secret versions.

infra/production (docs/avivops/phase-2/07-m13-plan.md decisions 4-9): deletion_protection and
prevent_destroy on what can't be lost; exactly the seven APIs, never disabled on destroy; the
secrets readable only by the pod's KSA principal; the alert policies read from
deploy/monitoring/*.json, with every key the files use carried by the mapping, and the channel
attached by ID only; the AR cleanup policy no longer in a JSON file.

infra/bootstrap (06-m12-plan.md decisions 1, 5-7, as trimmed in M12.0b) and 02 D15-D19.
Only the essentials:
- pinned Terraform and provider versions, and the lock file;
- no authoritative IAM, no service-account keys, no secret versions (no secret values in state);
- the state bucket's guards, and prevent_destroy on every pool, provider, SA and custom role;
- one WIF provider per pool, and each service account trusting its own pool only;
- the imported provider's mapping and condition equal to the M11 inventory, character for
  character (an import must show no change);
- the planner read-only and without secret values; github-terraform without project-IAM admin
  or project-level Artifact Registry roles; the custom role without secretmanager.versions.*;
- no email address or other "@" in infra/ except service-account addresses and workflow refs.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP = ROOT / "infra" / "bootstrap"
PRODUCTION = ROOT / "infra" / "production"
ROOTS = {"bootstrap": BOOTSTRAP, "production": PRODUCTION}
M11_PLAN = ROOT / "docs" / "avivops" / "phase-2" / "05-m11-plan.md"

TERRAFORM_VERSION = "1.17.3"
GOOGLE_PROVIDER_VERSION = "8.12.0"

# Which pool each service account may trust (decision 1).
SA_POOL = {
    "github_deployer": "github",
    "github_terraform": "github_terraform",
    "github_planner": "github_planner",
}


@dataclass(frozen=True)
class Block:
    kind: str  # "resource", "import", "terraform", ...
    labels: tuple[str, ...]
    body: str
    file: str


def _closing_brace(text: str, open_index: int) -> int:
    """Index of the brace matching text[open_index], skipping quoted strings and comments."""
    depth, i, n = 0, open_index, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "#" or text.startswith("//", i):
            i = text.find("\n", i)
            if i == -1:
                break
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise AssertionError(f"unbalanced braces from index {open_index}")


def _blocks(path: Path) -> list[Block]:
    text = path.read_text(encoding="utf-8")
    blocks = []
    for m in re.finditer(r'^(\w+)((?:\s+"[^"]*")*)\s*\{', text, re.M):
        end = _closing_brace(text, m.end() - 1)
        labels = tuple(re.findall(r'"([^"]*)"', m.group(2)))
        blocks.append(Block(m.group(1), labels, text[m.end() : end], path.name))
    return blocks


def _all_blocks(root: Path = BOOTSTRAP) -> list[Block]:
    return [b for path in sorted(root.glob("*.tf")) for b in _blocks(path)]


def _resources(rtype: str | None = None, root: Path = BOOTSTRAP) -> list[Block]:
    return [b for b in _all_blocks(root) if b.kind == "resource" and (rtype is None or b.labels[0] == rtype)]


def _resource(rtype: str, name: str, root: Path = BOOTSTRAP) -> Block:
    found = [b for b in _resources(rtype, root) if b.labels[1] == name]
    assert len(found) == 1, f"expected one {rtype}.{name}, found {len(found)}"
    return found[0]


def _attr(body: str, name: str) -> str | None:
    """A top-level `name = "string"` value, or None."""
    m = re.search(rf'^\s*{name}\s*=\s*"((?:[^"\\]|\\.)*)"', body, re.M)
    return m.group(1) if m else None


def _ref(body: str, name: str) -> str | None:
    """A top-level `name = <reference expression>` value, unquoted, or None."""
    m = re.search(rf"^\s*{name}\s*=\s*([^\s\"#][^\n#]*)", body, re.M)
    return m.group(1).strip() if m else None


def _roles(block: Block) -> list[str]:
    """The role(s) an IAM member block grants: a literal, a for_each set, or a custom role ref."""
    literal = _attr(block.body, "role")
    if literal is not None:
        return [literal]
    ref = _ref(block.body, "role")
    if ref == "each.key":
        m = re.search(r"for_each\s*=\s*toset\(\[(.*?)\]\)", block.body, re.S)
        assert m, f"{block.labels}: role = each.key without a toset([...]) for_each"
        return re.findall(r'"([^"]+)"', m.group(1))
    assert ref, f"{block.labels}: no role"
    return [ref]


def _members_of(sa: str) -> list[Block]:
    """Every IAM member block granting something to the given service account resource."""
    needle = f"google_service_account.{sa}.email"
    return [
        b for b in _resources() if b.labels[0].endswith("_iam_member") and needle in (_attr(b.body, "member") or "")
    ]


def _has_prevent_destroy(block: Block) -> bool:
    return re.search(r"lifecycle\s*\{[^}]*prevent_destroy\s*=\s*true", block.body) is not None


# --- versions ---------------------------------------------------------------------------------


@pytest.mark.parametrize("root", ROOTS.values(), ids=ROOTS.keys())
def test_terraform_and_provider_versions_are_pinned_exactly(root: Path) -> None:
    terraform = [b for b in _all_blocks(root) if b.kind == "terraform" and "required_version" in b.body]
    assert len(terraform) == 1
    body = terraform[0].body
    assert _attr(body, "required_version") == TERRAFORM_VERSION
    assert re.search(r'source\s*=\s*"hashicorp/google"', body)
    assert re.search(rf'version\s*=\s*"{re.escape(GOOGLE_PROVIDER_VERSION)}"', body)


@pytest.mark.parametrize("prefix", ROOTS.keys())
def test_state_is_in_the_gcs_bucket_under_the_root_s_prefix(prefix: str) -> None:
    backends = [b for b in _all_blocks(ROOTS[prefix]) if b.kind == "terraform" and "backend" in b.body]
    assert len(backends) == 1
    m = re.search(r'backend\s+"(\w+)"\s*\{(.*?)\}', backends[0].body, re.S)
    assert m and m.group(1) == "gcs"
    assert _attr(m.group(2), "bucket") == "aviv-517610-tfstate"
    assert _attr(m.group(2), "prefix") == prefix


@pytest.mark.parametrize("root", ROOTS.values(), ids=ROOTS.keys())
def test_lock_file_is_committed_for_both_platforms(root: Path) -> None:
    lock = (root / ".terraform.lock.hcl").read_text(encoding="utf-8")
    assert f'version     = "{GOOGLE_PROVIDER_VERSION}"' in lock
    # One h1: hash per platform locked (darwin_arm64 for the laptop, linux_amd64 for CI).
    assert len(re.findall(r'"h1:', lock)) >= 2


# --- forbidden resources ----------------------------------------------------------------------


@pytest.mark.parametrize("root", ROOTS.values(), ids=ROOTS.keys())
def test_no_authoritative_iam_keys_or_secret_versions(root: Path) -> None:
    types = {b.labels[0] for b in _resources(root=root)}
    data_types = {b.labels[0] for b in _all_blocks(root) if b.kind == "data"}
    # Reading a version would put a secret value into state just as surely as creating one.
    assert not {t for t in data_types if t.startswith("google_secret_manager_secret_version")}
    forbidden = {
        t
        for t in types
        if t.endswith(("_iam_policy", "_iam_binding"))
        or t in {"google_service_account_key", "google_secret_manager_secret_version"}
    }
    assert not forbidden, f"forbidden resource types: {sorted(forbidden)}"


# --- guards -----------------------------------------------------------------------------------


def test_state_bucket_is_private_versioned_and_guarded() -> None:
    body = _resource("google_storage_bucket", "tfstate").body
    assert _attr(body, "name") == "aviv-517610-tfstate"
    assert re.search(r"^\s*uniform_bucket_level_access\s*=\s*true", body, re.M)
    assert _attr(body, "public_access_prevention") == "enforced"
    assert re.search(r"^\s*force_destroy\s*=\s*false", body, re.M)
    assert re.search(r"versioning\s*\{\s*enabled\s*=\s*true\s*\}", body)
    assert _has_prevent_destroy(_resource("google_storage_bucket", "tfstate"))


@pytest.mark.parametrize(
    "rtype",
    [
        "google_iam_workload_identity_pool",
        "google_iam_workload_identity_pool_provider",
        "google_service_account",
        "google_project_iam_custom_role",
    ],
)
def test_identities_cannot_be_destroyed_by_a_plan(rtype: str) -> None:
    blocks = _resources(rtype)
    assert blocks, f"no {rtype} found"
    missing = [b.labels[1] for b in blocks if not _has_prevent_destroy(b)]
    assert not missing, f"{rtype} without prevent_destroy: {missing}"


# --- WIF trust (decision 1) -------------------------------------------------------------------


def test_one_provider_per_pool() -> None:
    pools = {b.labels[1] for b in _resources("google_iam_workload_identity_pool")}
    per_pool: dict[str, list[str]] = {p: [] for p in pools}
    for provider in _resources("google_iam_workload_identity_pool_provider"):
        ref = _ref(provider.body, "workload_identity_pool_id") or ""
        m = re.fullmatch(r"google_iam_workload_identity_pool\.(\w+)\.workload_identity_pool_id", ref)
        assert m, f"provider {provider.labels[1]} must reference its pool resource, got {ref!r}"
        per_pool[m.group(1)].append(provider.labels[1])
    assert set(per_pool) == set(SA_POOL.values())
    assert all(len(v) == 1 for v in per_pool.values()), per_pool


def test_every_provider_has_a_condition_on_this_repository_id() -> None:
    for provider in _resources("google_iam_workload_identity_pool_provider"):
        condition = _attr(provider.body, "attribute_condition") or ""
        assert condition.startswith("assertion.repository_id == '1451926991' && "), provider.labels


def test_each_service_account_trusts_only_its_own_pool() -> None:
    assert {b.labels[1] for b in _resources("google_service_account")} == set(SA_POOL)
    bindings = [
        b
        for b in _resources("google_service_account_iam_member")
        if _attr(b.body, "role") == "roles/iam.workloadIdentityUser"
    ]
    trusted: dict[str, list[str]] = {sa: [] for sa in SA_POOL}
    for b in bindings:
        sa_ref = _ref(b.body, "service_account_id") or ""
        m = re.fullmatch(r"google_service_account\.(\w+)\.name", sa_ref)
        assert m, f"{b.labels[1]}: service_account_id must reference an SA resource"
        member = _attr(b.body, "member") or ""
        assert member.startswith("principalSet://iam.googleapis.com/projects/${var.project_number}/")
        pools = re.findall(r"google_iam_workload_identity_pool\.(\w+)\.", member)
        assert len(pools) == 1, f"{b.labels[1]}: member must name exactly one pool: {member}"
        assert member.endswith("/attribute.repository_id/${var.github_repository_id}"), member
        trusted[m.group(1)].append(pools[0])
    assert trusted == {sa: [pool] for sa, pool in SA_POOL.items()}


def _m11_condition() -> str:
    text = M11_PLAN.read_text(encoding="utf-8")
    m = re.search(r"condition, exactly:\n\s*```\n\s*(.+?)\n\s*```", text)
    assert m, "the condition block in 05-m11-plan.md"
    return m.group(1).strip()


def _m11_mapping() -> dict[str, str]:
    text = M11_PLAN.read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.strip().startswith("- mapping: `google.subject"))
    return dict(re.findall(r"`([\w.]+) = ([\w.]+)`", line))


def test_imported_provider_matches_the_m11_inventory_exactly() -> None:
    provider = _resource("google_iam_workload_identity_pool_provider", "github_actions")
    assert _attr(provider.body, "workload_identity_pool_provider_id") == "github-actions"
    assert _attr(provider.body, "display_name") == "AvivOps GitHub deploy"
    assert _attr(provider.body, "attribute_condition") == _m11_condition()
    mapping_block = re.search(r"attribute_mapping\s*=\s*\{(.*?)\}", provider.body, re.S)
    assert mapping_block
    mapping = dict(re.findall(r'"([\w.]+)"\s*=\s*"([\w.]+)"', mapping_block.group(1)))
    assert mapping == _m11_mapping()
    assert len(mapping) == 5
    assert not re.search(r"^\s*allowed_audiences\s*=", provider.body, re.M)  # default audience
    assert _attr(provider.body, "issuer_uri") == "https://token.actions.githubusercontent.com"

    pool = _resource("google_iam_workload_identity_pool", "github")
    assert _attr(pool.body, "workload_identity_pool_id") == "github"
    assert _attr(pool.body, "display_name") == "GitHub Actions"


# --- roles (decision 7) -----------------------------------------------------------------------


def test_planner_is_read_only_and_cannot_read_secret_values() -> None:
    roles = [r for b in _members_of("github_planner") for r in _roles(b)]
    assert roles, "github-planner has no roles"
    bad = [
        r
        for r in roles
        if r in {"roles/viewer", "roles/editor", "roles/owner", "roles/browser"}
        or re.search(r"admin|Admin|editor|Editor|writer|Writer|secretAccessor|projects/", r)
    ]
    assert not bad, f"github-planner must hold read-only predefined roles only: {bad}"


def test_terraform_identity_has_no_iam_admin_and_ar_only_on_the_repository() -> None:
    members = _members_of("github_terraform")
    project_roles = [r for b in members if b.labels[0] == "google_project_iam_member" for r in _roles(b)]
    bad = [
        r
        for r in project_roles
        if r in {"roles/owner", "roles/editor", "roles/viewer"}
        or r.startswith(("roles/resourcemanager.", "roles/artifactregistry.", "roles/secretmanager."))
        or r in {"roles/iam.securityAdmin", "roles/iam.serviceAccountAdmin", "roles/iam.roleAdmin"}
    ]
    assert not bad, f"github-terraform project roles: {bad}"
    # M17.3: reading the cluster lists its node pools' instance groups. Autopilot only has node
    # pools while (and for hours after) a pod runs, so without this only some applies fail.
    assert "roles/compute.viewer" in project_roles
    repo = [b for b in members if b.labels[0] == "google_artifact_registry_repository_iam_member"]
    assert [_attr(b.body, "repository") for b in repo] == ["avivops"]


def test_custom_role_never_touches_secret_versions() -> None:
    roles = _resources("google_project_iam_custom_role")
    assert roles
    for role in roles:
        m = re.search(r"permissions\s*=\s*\[(.*?)\]", role.body, re.S)
        assert m, role.labels
        permissions = re.findall(r'"([^"]+)"', m.group(1))
        assert permissions
        assert all(p.startswith("secretmanager.secrets.") for p in permissions), permissions


# --- public repository ------------------------------------------------------------------------


def test_no_email_addresses_in_infra() -> None:
    allowed = re.compile(r"[\w-]+@aviv-517610\.iam\.gserviceaccount\.com|\.yml@")
    for path in sorted((ROOT / "infra").rglob("*")):
        if path.suffix not in {".tf", ".tfvars", ".hcl", ".md"} or ".terraform" in path.parts:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = allowed.sub("", line)
            assert "@" not in stripped, f"{path.relative_to(ROOT)}:{number}: {line.strip()}"


# --- infra/production (07-m13-plan.md) ----------------------------------------------------------

PRODUCTION_APIS = {
    "artifactregistry.googleapis.com",
    "compute.googleapis.com",
    "container.googleapis.com",
    "dns.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "secretmanager.googleapis.com",
}
MONITORING_DIR = ROOT / "deploy" / "monitoring"
KSA_PRINCIPAL = (
    "principal://iam.googleapis.com/projects/${var.project_number}/locations/global/"
    "workloadIdentityPools/${var.project_id}.svc.id.goog/subject/ns/avivops/sa/avivops"
)


def _locals(root: Path) -> str:
    return "\n".join(b.body for b in _all_blocks(root) if b.kind == "locals")


def _set_local(name: str) -> set[str]:
    m = re.search(rf"^\s*{name}\s*=\s*toset\(\[(.*?)\]\)", _locals(PRODUCTION), re.S | re.M)
    assert m, f"local.{name} = toset([...])"
    return set(re.findall(r'"([^"]+)"', m.group(1)))


def test_cluster_has_deletion_protection() -> None:
    body = _resource("google_container_cluster", "avivops", PRODUCTION).body
    assert re.search(r"^\s*deletion_protection\s*=\s*true", body, re.M)
    assert re.search(r"^\s*enable_autopilot\s*=\s*true", body, re.M)


@pytest.mark.parametrize(
    ("rtype", "name"),
    [
        ("google_container_cluster", "avivops"),
        ("google_compute_global_address", "avivops"),
        ("google_dns_record_set", "api"),
        ("google_secret_manager_secret", "avivops"),
        ("google_artifact_registry_repository", "avivops"),
    ],
)
def test_what_cannot_be_lost_has_prevent_destroy(rtype: str, name: str) -> None:
    assert _has_prevent_destroy(_resource(rtype, name, PRODUCTION))


def test_exactly_the_seven_apis_never_disabled_on_destroy() -> None:
    body = _resource("google_project_service", "production", PRODUCTION).body
    assert _ref(body, "for_each") == "local.production_apis"
    assert _set_local("production_apis") == PRODUCTION_APIS
    assert re.search(r"^\s*disable_on_destroy\s*=\s*false", body, re.M)
    assert len(_resources("google_project_service", PRODUCTION)) == 1


def test_secrets_are_readable_only_by_the_pod() -> None:
    assert _set_local("secrets") == {"anthropic-api-key", "github-app-private-key", "github-webhook-secret"}
    m = re.search(r'^\s*workload_principal\s*=\s*"([^"]+)"', _locals(PRODUCTION), re.M)
    assert m and m.group(1) == KSA_PRINCIPAL
    members = [b for b in _resources(root=PRODUCTION) if b.labels[0].startswith("google_secret_manager_secret_iam")]
    assert [b.labels[0] for b in members] == ["google_secret_manager_secret_iam_member"]
    assert _attr(members[0].body, "role") == "roles/secretmanager.secretAccessor"
    assert _ref(members[0].body, "member") == "local.workload_principal"


# The alert policies (decision 6).


def _json_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _json_keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _json_keys(v)}
    return set()


def test_alert_policies_are_read_from_the_json_files() -> None:
    body = _resource("google_monitoring_alert_policy", "avivops", PRODUCTION).body
    assert _ref(body, "for_each") == "local.alert_policies"
    locals_text = _locals(PRODUCTION)
    assert '"${path.module}/../../deploy/monitoring"' in locals_text
    assert re.search(r'fileset\(local\.monitoring_dir,\s*"alert-\*\.json"\)', locals_text)
    assert "jsondecode(file(" in locals_text
    assert sorted(MONITORING_DIR.glob("alert-*.json"))


def test_every_key_in_the_json_files_is_mapped() -> None:
    """A key the mapping doesn't read would never reach GCP: adding one must fail here first."""
    text = (PRODUCTION / "monitoring.tf").read_text(encoding="utf-8")
    mapped = {seg for chain in re.findall(r"\.value((?:\.[A-Za-z]+)+)", text) for seg in chain.split(".") if seg}
    for path in sorted(MONITORING_DIR.glob("alert-*.json")):
        unmapped = _json_keys(json.loads(path.read_text(encoding="utf-8"))) - mapped
        assert not unmapped, f"{path.name}: keys not carried by monitoring.tf: {sorted(unmapped)}"


def test_the_channel_is_attached_by_id_from_tfvars_only() -> None:
    body = _resource("google_monitoring_alert_policy", "avivops", PRODUCTION).body
    assert re.search(r"^\s*notification_channels\s*=\s*\[var\.notification_channel\]", body, re.M)
    code = "".join(p.read_text(encoding="utf-8") for p in PRODUCTION.glob("*.tf"))
    assert not re.search(r"notificationChannels/\d", code), "a concrete channel ID belongs in terraform.tfvars only"
    tfvars = (PRODUCTION / "terraform.tfvars").read_text(encoding="utf-8")
    channel_lines = [ln for ln in tfvars.splitlines() if "channel" in ln and not ln.lstrip().startswith("#")]
    assert len(channel_lines) == 1
    assert re.fullmatch(
        r'notification_channel\s*=\s*"projects/aviv-517610/notificationChannels/\d+"', channel_lines[0].strip()
    )


def test_ar_cleanup_policy_lives_only_in_terraform() -> None:
    assert not (ROOT / "deploy" / "artifact-registry-cleanup.json").exists()
    body = _resource("google_artifact_registry_repository", "avivops", PRODUCTION).body
    assert body.count("cleanup_policies {") == 2
    assert re.search(r"^\s*cleanup_policy_dry_run\s*=\s*false", body, re.M)

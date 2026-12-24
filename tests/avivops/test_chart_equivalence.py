"""AvivOps M15.3: the chart renders exactly what deploy/k8s/ declares. Offline.

Temporary: deleted in M16 together with deploy/k8s/. Until then deploy.sh applies those files,
and because of this equality test_helm_chart.py's policies cover them too
(docs/avivops/phase-2/09-m15-plan.md decision 6). Also here: the two checks equality can't make,
the Namespace (not in the chart, D21) and secret-looking text in the files' comments.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from test_helm_chart import NAMESPACE, SECRET_PATTERNS, _render

K8S_DIR = Path(__file__).resolve().parents[2] / "deploy" / "k8s"


def _manifests() -> dict[str, dict[str, Any]]:
    docs = [doc for path in sorted(K8S_DIR.glob("*.yaml")) for doc in yaml.safe_load_all(path.read_text()) if doc]
    by_kind = {doc["kind"]: doc for doc in docs}
    assert len(by_kind) == len(docs), "expected one object of each kind"
    return by_kind


def test_the_live_chart_equals_the_manifests() -> None:
    manifests = _manifests()
    del manifests["Namespace"]
    image = manifests["Deployment"]["spec"]["template"]["spec"]["containers"][0]["image"]
    chart = _render(live=True, tag=image.rpartition(":")[2])
    # The one intended difference: Helm must never delete the certificate.
    assert chart["ManagedCertificate"]["metadata"].pop("annotations") == {"helm.sh/resource-policy": "keep"}
    assert chart == manifests


def test_the_namespace_manifest() -> None:
    assert _manifests()["Namespace"]["metadata"]["name"] == NAMESPACE


def test_no_secret_looking_text_in_the_manifests() -> None:
    for path in K8S_DIR.glob("*.yaml"):
        assert not SECRET_PATTERNS.search(path.read_text(encoding="utf-8")), path.name

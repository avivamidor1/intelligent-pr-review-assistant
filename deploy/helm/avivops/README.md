# deploy/helm/avivops — the AvivOps chart

The AvivOps workload on GKE Autopilot as one Helm chart (architecture [D21, D22](../../../docs/avivops/phase-2/02-architecture.md); plan [09-m15-plan.md](../../../docs/avivops/phase-2/09-m15-plan.md)).

> **Not deployed yet.** Until M16, [`deploy/deploy.sh`](../../deploy.sh) applies [`deploy/k8s/`](../../k8s/README.md), and a test keeps the chart equal to those files. Don't run `helm install` or `helm upgrade` before M16's adoption: the live objects don't belong to a Helm release yet.

## Files

| File | Content |
|---|---|
| `values.yaml` | Safe defaults: paused, `INFO`, resources |
| [`../values-production.yaml`](../values-production.yaml) | The declared state of production. Identifiers only, no secret values, no image tag |
| `values.schema.json` | Required values, types and formats. Unknown keys are refused, so a typo fails |
| `templates/` | One file per object: ServiceAccount, SecretProviderClass, Deployment, BackendConfig, Service, ManagedCertificate, FrontendConfig, Ingress |

- **`live`** changes two things only. `false`: 0 pods and no Ingress, so no load balancer. `true`: 1 pod and the Ingress (≈ $0.04/h).
- **`image.tag`** is in no file. The deploy passes the commit's first 12 hex characters, with `--set-string`: plain `--set` turns an all-digit tag into a number, which the schema refuses.
- **The certificate is never deleted by Helm** (`helm.sh/resource-policy: keep`): a new one takes 60–90 minutes.
- **The Namespace isn't in the chart**: Helm would delete everything in it on an uninstall.
- **To change an object that exists in both places before M16**, edit the chart *and* `deploy/k8s/`; the equivalence test fails otherwise.

## Check it (offline, free)

Needs Helm 4.3.3. These render or test files and never contact a cluster.

```bash
uv run pytest -q tests/avivops/test_helm_chart.py tests/avivops/test_chart_equivalence.py
```

```bash
helm template avivops deploy/helm/avivops -n avivops -f deploy/helm/values-production.yaml --set-string image.tag=0123456789ab
```

Add `--set live=true` to see the live rendering. CI runs the same tests in `lint-test`.

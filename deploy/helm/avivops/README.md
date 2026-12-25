# deploy/helm/avivops — the AvivOps chart

The AvivOps workload on GKE Autopilot as one Helm chart (architecture [D21, D22](../../../docs/avivops/phase-2/02-architecture.md); plan [09-m15-plan.md](../../../docs/avivops/phase-2/09-m15-plan.md)).

A merge to `main` deploys it (release `avivops`, namespace `avivops`). **Git decides everything, including paused or live**; a change made by hand lasts until the next deploy. Alerts, failures, rotation and renewals: [runbook](../../../docs/avivops/phase-1/runbook.md).

> **Never run `helm uninstall`**, and never add `--rollback-on-failure` to a first install over existing objects: both delete everything except the certificate.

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

## Check it (offline, free)

Needs Helm 4.3.3. These render or test files and never contact a cluster.

```bash
uv run pytest -q tests/avivops/test_helm_chart.py
```

```bash
helm template avivops deploy/helm/avivops -n avivops -f deploy/helm/values-production.yaml --set-string image.tag=0123456789ab
```

Add `--set live=true` to see the live rendering. CI runs the same tests in `lint-test`.

## Deploy

A merge that changes the code, the image files, the chart, its values, the deploy scripts or `deploy.yml` ([`deploy/changed.sh`](../../changed.sh)) runs [`deploy.yml`](../../../.github/workflows/deploy.yml): CI → keyless Google login → build → smoke test → push `:<commit sha12>` → `helm upgrade` → [`deploy/workload.sh verify`](../../workload.sh). Changes are compared with the last run; if that one failed or was replaced, everything is applied and deployed, so nothing it left behind is forgotten, even after a revert. *Actions → deploy → Run workflow* always deploys `main`.

| Git says | The deploy does |
|---|---|
| `live: false` | Updates the objects; starts no pod. The smoke test and the E2E prove the image |
| `live: true` | Restarts the pod on the new image (`Recreate`: webhooks in that window get a 502), then waits until HTTPS is stable. If the pod isn't Ready within 5 minutes, Helm goes back to the previous revision and the run is red; **the service is down until then** ([what to do](../../../docs/avivops/phase-1/runbook.md#failed-deploy)) |

## Pause and resume

**Normally by PR:** change `live` in `values-production.yaml`. In an emergency, from an up-to-date `main`:

```bash
deploy/workload.sh status
```

```bash
deploy/workload.sh pause
```

```bash
deploy/workload.sh resume
```

`resume` waits up to 15 minutes for HTTPS (usually 4–6). `pause` waits until the load balancer is gone. If Helm fails, `pause` does it with `kubectl` and exits with an error: repair the release (below).

| State | Costs (us-central1, checked 2026-12-14) |
|---|---|
| Live | Load balancer $0.025/h + pod ≈ $0.016/h ≈ **$0.04/h** |
| Paused | The static IP, $0.01/h |

The cluster fee is covered by the GKE free tier while this is the billing account's only cluster. While paused, the IP, DNS record, certificate, BackendConfig and FrontendConfig stay, so a resume needs no DNS change and no new certificate. Webhooks sent while paused are lost; redeliver them from the App's *Advanced → Recent Deliveries*, or push again.

**Certificate:** it lasts 45 days and renews from about 15 days before its expiry, only while the load balancer is up, so it needs a [live window](../../../docs/avivops/phase-1/runbook.md#certificate-renewal) about every 45 days. If it ever expired and doesn't recover within ~90 minutes of being live: `kubectl -n avivops delete managedcertificate avivops`, then run the deploy workflow, which creates it again.

## E2E after every deploy

[`e2e.yml`](../../../.github/workflows/e2e.yml) runs after each deploy, or on demand. It opens a small PR in `avivamidor1/avivops-sandbox`, expects one AvivOps comment, pushes again, expects the *same* comment updated, and cleans up.
- Paused: it resumes, tests and pauses again, also when the test fails (≈ 10 min, ≈ $0.03). Live: it only tests (≈ $0.02). Nothing deployed: it is skipped.
- **Red `restore` job:** the load balancer may still be up (≈ $0.6/day). Run `deploy/workload.sh pause`.
- **Its token expires on 2027-03-15** (runbook, "E2E token renewal").

By hand, against a live workload:

```bash
E2E_GITHUB_TOKEN_FILE=~/.avivops/e2e_token E2E_REPO=avivamidor1/avivops-sandbox E2E_APP_CLIENT_ID=Iv23linHMZIiCHxJJEho AVIVOPS_URL=https://api.avivops.com uv run python tests/e2e/run_e2e.py
```

## Roll back

**Normally: a revert PR.** In an emergency, from an up-to-date `main`, put back an earlier image and nothing else (it lasts until the next deploy):

```bash
gcloud artifacts docker images list us-central1-docker.pkg.dev/aviv-517610/avivops/avivops --include-tags --sort-by=~UPDATE_TIME --limit=10
```

```bash
helm upgrade avivops deploy/helm/avivops -n avivops --reuse-values --set-string image.tag=<sha12> --force-conflicts --rollback-on-failure --wait --timeout 5m
```

Don't use `helm rollback` for this: some revisions are the E2E's, with `live: true`, and would start the load balancer.

## Repair a stuck release

If a job is killed during an upgrade, the release stays `pending-upgrade` and every later one fails with *another operation is in progress*. Find the last `deployed` revision, check that its `live` is what you want, and go back to it:

```bash
helm history avivops -n avivops
```

```bash
helm get values avivops -n avivops --revision <n>
```

```bash
helm rollback avivops <n> -n avivops --force-conflicts --wait
```

Then run the deploy workflow.

## Look at it

```bash
kubectl -n avivops get deploy,pods,ingress,managedcertificate
```

```bash
kubectl -n avivops port-forward svc/avivops 8080:80
```

```bash
curl -i https://api.avivops.com/healthz
```

`/healthz` answers 200; an unsigned `POST /webhooks/github` answers 401; `http://` redirects with 308. Load balancer details: `gcloud compute backend-services list`, `gcloud compute ssl-certificates list`. Never print the mounted secrets; `ls -ln /run/secrets/avivops` shows whether they are there.

**Restart**, also to pick up a rotated secret: `kubectl -n avivops rollout restart deploy/avivops`. Running reviews get up to 90 s to finish; queued ones are lost.

## Rebuild the cluster

The IP, DNS record, secrets, their IAM and the images live outside the cluster and survive it. Terraform recreates the cluster, locally by you ([04 §6](../../../docs/avivops/phase-2/04-manual-prerequisites.md#6-rebuild-from-nothing-for-reference)). Then:
1. **`live: false` in Git** before the first deploy: Helm creates the custom resources after the Deployment and the Ingress, which only matters if pods or a load balancer start at once.
2. *Actions → deploy → Run workflow* creates the namespace and the release.
3. A PR with `live: true`. The new certificate takes 60–90 minutes.

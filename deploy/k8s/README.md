# deploy/k8s — AvivOps on GKE Autopilot

Plain manifests (architecture D10), applied by [`deploy/deploy.sh`](../deploy.sh), which `.github/workflows/deploy.yml` runs on every merge to `main` that changes the image or the manifests (M8). The numeric prefixes set the apply order: the script applies the files alphabetically, and the Namespace must exist first. **Never `kubectl apply -f deploy/k8s/` by hand any more:** the image tag in `30-deployment.yaml` is only the bootstrap tag (M6), so a whole-directory apply rolls the cluster back to it (and also recreates the Ingress and sets `replicas: 1`). Plans and verification: [10-m6-plan.md](../../docs/avivops/phase-1/10-m6-plan.md) (workload), [11-m7-plan.md](../../docs/avivops/phase-1/11-m7-plan.md) (public HTTPS endpoint) and [12-m8-plan.md](../../docs/avivops/phase-1/12-m8-plan.md) (CI/CD).

**Being replaced:** the [Helm chart](../helm/avivops/README.md) renders the same objects (M15) and takes over in M16, which deletes this directory. Until then these files are what runs; change an object here and in the chart together.

**Operations** (alerts, failures, rotation, renewals): [`docs/avivops/phase-1/runbook.md`](../../docs/avivops/phase-1/runbook.md). Alert policies: [`../monitoring/`](../monitoring/) (M10). Phase 1 is complete (M0–M10).

| File | Object | Notes |
|---|---|---|
| `00-namespace.yaml` | Namespace `avivops` | |
| `10-serviceaccount.yaml` | ServiceAccount `avivops` | IAM principal for Secret Manager (Workload Identity Federation for GKE); no token mounted |
| `20-secretproviderclass.yaml` | SecretProviderClass `avivops-secrets` | Needs the cluster's Secret Manager add-on. Mounts 3 secrets as files |
| `30-deployment.yaml` | Deployment `avivops` | 1 replica, `Recreate`, non-root 10001, read-only root FS, probes on `/healthz`, grace 120 s |
| `35-backendconfig.yaml` | BackendConfig `avivops` | LB health check: HTTP `/healthz` on 8080 (explicit, since the pod is often at 0 when the Ingress is created) |
| `40-service.yaml` | Service `avivops` (ClusterIP) | port 80 → 8080; container-native LB (NEG) and the BackendConfig |
| `50-managedcertificate.yaml` | ManagedCertificate `avivops` | Google-managed certificate for `api.avivops.com` |
| `51-frontendconfig.yaml` | FrontendConfig `avivops` | HTTP → HTTPS, 308 |
| `60-ingress.yaml` | Ingress `avivops` | Global external Application Load Balancer on the static IP `avivops-ip` (`34.117.122.90`); one host, `api.avivops.com`. **The only object deleted to pause the LB** |

Outside the cluster (created once by hand, M7.1–M7.2): the global static IP `avivops-ip` and the A record `api.avivops.com → 34.117.122.90` in the Cloud DNS zone `avivops-com`. The GitHub App's webhook URL is `https://api.avivops.com/webhooks/github`.

**No secrets here.** Only the names of Secret Manager secrets appear. Values reach the pod as read-only files under `/run/secrets/avivops/` and are read through `AVIVOPS_WEBHOOK_SECRET_FILE`, `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH` and `ANTHROPIC_API_KEY_FILE`. `tests/avivops/test_helm_chart.py` enforces this and the rest of the policy offline on the [Helm chart](../helm/avivops/README.md), and `test_chart_equivalence.py` keeps these files equal to it.

## Prerequisites (once; docs/avivops/phase-1/04-external-setup-checklist.md C1–C9)

| Resource | Value |
|---|---|
| Project | `aviv-517610` (number `936912439652`), region `us-central1` |
| Artifact Registry | `us-central1-docker.pkg.dev/aviv-517610/avivops/avivops` |
| Cluster | Autopilot `avivops`, `us-central1`, `--enable-secret-manager` |
| Secrets | `github-webhook-secret`, `github-app-private-key`, `anthropic-api-key` |
| IAM | `roles/secretmanager.secretAccessor` on each secret for `principal://iam.googleapis.com/projects/936912439652/locations/global/workloadIdentityPools/aviv-517610.svc.id.goog/subject/ns/avivops/sa/avivops` |
| CI identity (M8.4, C9) | WIF pool `github`, provider `github-actions` (repository ID `1451926991`, `main`, `deploy.yml`, environment `production`); service account `github-deployer@aviv-517610.iam.gserviceaccount.com` (AR writer on `avivops`, `container.developer`); no keys |

## Deploy (M8): merge to `main`

A merged PR that changes `src/`, `pyproject.toml`, `uv.lock`, the Dockerfile, `deploy/` or the workflows starts `deploy.yml`: CI (ruff, tests, image smoke test) → Workload Identity Federation as `github-deployer` (no key) → `docker build --platform linux/amd64` → smoke test of that image → push `us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:<first 12 hex of the commit SHA>` → GKE credentials → `deploy/deploy.sh <image>`. Docs-only merges don't deploy. *Actions → deploy → Run workflow* deploys `main`'s head on demand. One deploy runs at a time.

**`deploy.sh` keeps the paused or live state.** It reads the Deployment's replicas and whether the Ingress exists, applies every manifest except the Deployment and the Ingress, applies the Deployment with the new image (one rollout), re-applies the Ingress **only if it existed**, and waits for the rollout (`/healthz` readiness). Then:

| State before | What the deploy does | State after | Extra cost |
|---|---|---|---|
| **Paused** (replicas 0, no Ingress) | starts one pod to prove the image runs, then scales back to 0 (also if a step fails) | paused, the new image in the template | ~2½ min of pod time from a cold start (new Autopilot node), < $0.001 |
| **Live** (replicas 1 + Ingress) | restarts on the new image (`Recreate`: deliveries in that window get a 502), then checks `https://api.avivops.com/healthz` 200 and an unsigned webhook 401 | live | none |
| *Short break* (Ingress, replicas 0) | as paused, keeps the Ingress | short break | as paused |

Don't pause or resume by hand while a deploy runs: the script reads the state once, at its start.

## E2E after every deploy (M9)

When a `deploy.yml` run on `main` succeeds, `.github/workflows/e2e.yml` starts (also *Actions → e2e → Run workflow*). It runs in the same concurrency group, so never during a deploy, and **keeps the state it found**:

| State before | What the E2E does | State after | Cost |
|---|---|---|---|
| **Paused** | a free token check (`run_e2e.py --check-token`: a missing or expired token fails here, before any cost), `deploy/workload.sh resume` (HTTPS ~4–5½ min; waits up to 15 for 3 rounds in a row of `/healthz` 200 + unsigned webhook 401), the E2E, then the separate `restore` job runs `deploy/workload.sh pause`, **also when the E2E fails, times out or is cancelled** | paused | ~10 min of LB + pod ≈ $0.007, plus two reviews ≈ $0.02 (Anthropic) |
| **Live** | the E2E only | live | two reviews ≈ $0.02 |
| *Short break* / no Deployment | fails at once, changes nothing | unchanged | — |

The E2E (`tests/e2e/run_e2e.py`) opens a small docs PR in `avivamidor1/avivops-sandbox` on a branch `avivops-e2e/…`, waits for one AvivOps comment for the head commit, pushes once more and expects the **same** comment updated, then closes the PR and deletes the branch (on success and failure). A red `restore` job means the LB may still be up (≈ $0.6/day): run `deploy/workload.sh pause`.

**Token reminder:** the E2E uses the fine-grained token `avivops-e2e` (only `avivops-sandbox`), stored as the `production` environment secret `E2E_GITHUB_TOKEN`. **It expires on 2027-03-15** (90 days). After that every E2E run fails at its preflight with 401. Before then: create a new one the same way (checklist G8) and replace the secret with `gh secret set E2E_GITHUB_TOKEN --env production --repo avivamidor1/intelligent-pr-review-assistant < ~/.avivops/e2e_token`.

By hand, against a live workload (from the repository root; your own token file):

```bash
E2E_GITHUB_TOKEN_FILE=~/.avivops/e2e_token E2E_REPO=avivamidor1/avivops-sandbox E2E_APP_CLIENT_ID=Iv23linHMZIiCHxJJEho AVIVOPS_URL=https://api.avivops.com uv run python tests/e2e/run_e2e.py
```

**By hand** (same script, your credentials; e.g. after a cluster rebuild, or to redeploy a tag):

```bash
gcloud container clusters get-credentials avivops --location us-central1
deploy/deploy.sh --dry-run us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:<sha12>   # server dry run, changes nothing
deploy/deploy.sh us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:<sha12>
```

Which image is deployed, and which exist:

```bash
kubectl -n avivops get deploy avivops -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
gcloud artifacts docker images list us-central1-docker.pkg.dev/aviv-517610/avivops/avivops --include-tags --sort-by=~UPDATE_TIME --limit=10
```

Artifact Registry keeps the 10 newest images and deletes older ones after 30 days (cleanup policies in [`infra/production/registry.tf`](../../infra/production/registry.tf), Terraform since M13; first applied by hand in Phase 1 M8.4). **Rollback** = `deploy/deploy.sh` with an earlier tag from that list (or `kubectl -n avivops rollout undo deploy/avivops` while live); see the [runbook](../../docs/avivops/phase-1/runbook.md#rollback) (rehearsed on the paused path in M10.4).

Building locally is only for experiments (`docker build --platform linux/amd64 -t avivops:dev .`, then `deploy/smoke-test.sh avivops:dev`). Images reach Artifact Registry only through `deploy.yml`.

## Check

```bash
kubectl -n avivops get pods -o wide
kubectl -n avivops port-forward svc/avivops 8080:80     # in another terminal
curl -i http://127.0.0.1:8080/healthz                    # 200
curl -i -X POST http://127.0.0.1:8080/webhooks/github    # 401 (unsigned)
kubectl -n avivops logs deploy/avivops
```

Never print the mounted files' contents. To check they are readable, list them only: `ls -ln /run/secrets/avivops`.

## Public endpoint (M7)

```bash
kubectl -n avivops get ingress,managedcertificate
curl -sS https://api.avivops.com/healthz                        # 200 {"status":"ok"}, valid certificate
curl -sSI http://api.avivops.com/healthz                         # 308 → https://…
curl -sS -X POST https://api.avivops.com/webhooks/github         # 401 (unsigned)
gcloud compute backend-services list --format="value(name)"      # then:
gcloud compute backend-services get-health <name> --global       # HEALTHY
gcloud compute ssl-certificates list                             # ACTIVE, and the expiry date
```

A brand-new Ingress takes ~10 minutes before HTTPS answers (resets and empty replies until then). A first certificate can take up to ~60–90 minutes; the `ManagedCertificate` status may still say `Provisioning` for a while after HTTPS already works.

## Pause and resume (stop paying when you're not testing)

What bills (us-central1, prices checked 2026-12-14): the **load balancer's forwarding rules**, $0.025/h for up to 5 rules, as long as the Ingress exists, **even with the pod at 0**; the **pod**, ≈ $0.016/h while running; the **static IP**, free while the LB uses it and **$0.01/h (≈ $7.3/month) while paused**. The cluster fee ($0.10/h) is covered by the GKE free tier while this is the billing account's only Autopilot/zonal cluster. Secrets, IAM, images and DNS cost cents a month.

So the workload is **paused by default** and resumed for testing or demos (11-m7-plan.md, decision 9). Since M9 the commands are in [`../workload.sh`](../workload.sh) (`status`, `resume`, `pause`, each `--dry-run`-able except `status`); the raw `kubectl` commands below are what it runs. Pausing deletes only the Ingress; the static IP, the DNS record, the `ManagedCertificate` (and its Google certificate), the BackendConfig and FrontendConfig stay, so a resume needs no DNS change and no new certificate.

| | Commands | Takes | Charges while in this state |
|---|---|---|---|
| **Pause** (Ingress first, so traffic stops before the pod drains) | **`deploy/workload.sh pause`**, i.e.<br>`kubectl -n avivops delete -f deploy/k8s/60-ingress.yaml`<br>`kubectl -n avivops scale deploy/avivops --replicas=0` | seconds (running reviews drain first, ≤ 90 s) | IP only: $0.01/h |
| **Resume** (changed in M8) | **`deploy/workload.sh resume`** (waits up to 15 min until HTTPS is stable: 3 rounds in a row, 10 s apart, of `/healthz` 200 and an unsigned webhook 401; a single 200 isn't enough while a new LB's routing spreads), i.e.<br>`kubectl apply -f deploy/k8s/60-ingress.yaml`<br>`kubectl -n avivops scale deploy/avivops --replicas=1`<br>`kubectl -n avivops rollout status deploy/avivops --timeout=5m`<br>then wait for `curl -sS https://api.avivops.com/healthz` → 200 | pod Ready ~40 s on a warm node, ~2½ min from a cold one (M8.6); **HTTPS ~5½ min** (measured 2026-12-14) | LB $0.025/h + pod ≈ $0.016/h ≈ **$0.04/h** (the IP is then free) |
| **Is it running?** | `deploy/workload.sh status` (prints `paused`, `live`, `break` or `absent`)<br>`kubectl -n avivops get deploy,pods,ingress`<br>`gcloud compute forwarding-rules list` (empty while paused) | | |
| *Short break* (pod only) | `kubectl -n avivops scale deploy/avivops --replicas=0` | | **The LB keeps billing** ($0.025/h). Only for a few minutes |

Resume is the mirror image of the pause and keeps the deployed image. Until M8 it was `kubectl apply -f deploy/k8s/`; that now rolls the image back to the bootstrap tag, so don't use it. Webhooks GitHub sends while paused aren't delivered and aren't retried. Redeliver them from the App's *Advanced → Recent Deliveries*, or push again.

**Certificate renewal:** the Google-managed certificate lasts 45 days (the current one expires 2027-01-28) and is renewed from about 30 days before expiry, **only while the LB is up**. Resume for a while in that window (from about 2026-12-29) and check that `gcloud compute ssl-certificates list` shows a later expiry. If a resume ever finds it expired or failed, wait for re-provisioning (up to ~60–90 min), or `kubectl delete -f deploy/k8s/50-managedcertificate.yaml` and apply it again.

**Long break:** to stop the IP charge too, pause, then `gcloud compute addresses delete avivops-ip --global` and delete the A record (`gcloud dns record-sets delete api.avivops.com. --zone=avivops-com --type=A`). Coming back means reserving a new IP, a new A record, updating `FORWARDED_ALLOW_IPS` in `30-deployment.yaml` and its test, and a new certificate.

### Full teardown and rebuild (only if needed)

Deleting the cluster saves nothing more while the free tier covers it. Use it to clean up for good, or if the free tier stops applying.

```bash
gcloud container clusters delete avivops --location us-central1 --quiet   # ~5 min
```

The static IP and the DNS record are outside the cluster and survive too (delete them separately, see "Long break"). Secrets, their IAM bindings and the images survive: the IAM principal names the namespace and service account, not the cluster. To bring it back:

```bash
gcloud container clusters create-auto avivops --location us-central1 --enable-secret-manager   # ~10 min
gcloud container clusters get-credentials avivops --location us-central1
deploy/deploy.sh us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:<newest tag>   # no Deployment yet = paused: verifies, ends at 0
```

Then resume as above. (Or *Actions → deploy → Run workflow*, which does the same with `main`'s head.)

## Restart, rotate

- Restart (or pick up a rotated secret version): `kubectl -n avivops rollout restart deploy/avivops`. The old pod drains running reviews for up to 90 s; queued reviews are lost (D3).
- Remove only the workload (namespace, pod, service, Ingress and the managed certificate; the cluster, IP and DNS stay): `kubectl delete -f deploy/k8s/`. To bring it back, `deploy/deploy.sh <image>` (ends paused), then resume; the new certificate takes up to ~60–90 min.

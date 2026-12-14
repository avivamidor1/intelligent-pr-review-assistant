# deploy/k8s — AvivOps on GKE Autopilot

Plain manifests (architecture D10), applied with `kubectl apply -f deploy/k8s/`. The numeric prefixes set the apply order: kubectl reads a directory's files alphabetically, and the Namespace must exist first. Plans and verification: [10-m6-plan.md](../../docs/avivops/phase-1/10-m6-plan.md) (workload) and [11-m7-plan.md](../../docs/avivops/phase-1/11-m7-plan.md) (public HTTPS endpoint).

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

**No secrets here.** Only the names of Secret Manager secrets appear. Values reach the pod as read-only files under `/run/secrets/avivops/` and are read through `AVIVOPS_WEBHOOK_SECRET_FILE`, `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH` and `ANTHROPIC_API_KEY_FILE`. `tests/avivops/test_k8s_manifests.py` enforces this and the rest of the policy offline.

## Prerequisites (once; docs/avivops/phase-1/04-external-setup-checklist.md C1–C7)

| Resource | Value |
|---|---|
| Project | `aviv-517610` (number `936912439652`), region `us-central1` |
| Artifact Registry | `us-central1-docker.pkg.dev/aviv-517610/avivops/avivops` |
| Cluster | Autopilot `avivops`, `us-central1`, `--enable-secret-manager` |
| Secrets | `github-webhook-secret`, `github-app-private-key`, `anthropic-api-key` |
| IAM | `roles/secretmanager.secretAccessor` on each secret for `principal://iam.googleapis.com/projects/936912439652/locations/global/workloadIdentityPools/aviv-517610.svc.id.goog/subject/ns/avivops/sa/avivops` |

## Build and push an image

The tag is the commit whose source is in the image (`git rev-parse --short=12 HEAD`). Autopilot nodes are `linux/amd64`.

```bash
TAG=$(git rev-parse --short=12 HEAD)
IMAGE=us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:$TAG
docker build --platform linux/amd64 -t "$IMAGE" .
docker push "$IMAGE"
```

Then set that tag in `30-deployment.yaml`. M8 automates this with `kubectl set image`.

## Deploy

```bash
gcloud container clusters get-credentials avivops --location us-central1
kubectl apply --dry-run=server -f deploy/k8s/
kubectl apply -f deploy/k8s/
kubectl -n avivops rollout status deploy/avivops --timeout=5m
```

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

So the workload is **paused by default** and resumed for testing or demos (11-m7-plan.md, decision 9). Pausing deletes only the Ingress; the static IP, the DNS record, the `ManagedCertificate` (and its Google certificate), the BackendConfig and FrontendConfig stay, so a resume needs no DNS change and no new certificate.

| | Commands | Takes | Charges while in this state |
|---|---|---|---|
| **Pause** (Ingress first, so traffic stops before the pod drains) | `kubectl -n avivops delete -f deploy/k8s/60-ingress.yaml`<br>`kubectl -n avivops scale deploy/avivops --replicas=0` | seconds (running reviews drain first, ≤ 90 s) | IP only: $0.01/h |
| **Resume** | `kubectl apply -f deploy/k8s/`<br>`kubectl -n avivops rollout status deploy/avivops --timeout=5m`<br>then wait for `curl -sS https://api.avivops.com/healthz` → 200 | pod Ready ~40 s; **HTTPS ~5½ min** (measured 2026-12-14) | LB $0.025/h + pod ≈ $0.016/h ≈ **$0.04/h** (the IP is then free) |
| **Is it running?** | `kubectl -n avivops get deploy,pods,ingress`<br>`gcloud compute forwarding-rules list` (empty while paused) | | |
| *Short break* (pod only) | `kubectl -n avivops scale deploy/avivops --replicas=0` | | **The LB keeps billing** ($0.025/h). Only for a few minutes |

`kubectl apply -f deploy/k8s/` both recreates the Ingress and sets `replicas: 1`, so it is the resume, and it also undoes a pause. Webhooks GitHub sends while paused aren't delivered and aren't retried. Redeliver them from the App's *Advanced → Recent Deliveries*, or push again.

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
kubectl apply -f deploy/k8s/ && kubectl -n avivops rollout status deploy/avivops --timeout=5m
```

## Restart, rotate

- Restart (or pick up a rotated secret version): `kubectl -n avivops rollout restart deploy/avivops`. The old pod drains running reviews for up to 90 s; queued reviews are lost (D3).
- Remove only the workload (namespace, pod, service, Ingress and the managed certificate; the cluster, IP and DNS stay): `kubectl delete -f deploy/k8s/`. A later apply then provisions a new certificate (up to ~60–90 min).

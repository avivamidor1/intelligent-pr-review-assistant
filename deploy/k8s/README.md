# deploy/k8s — AvivOps on GKE Autopilot

Plain manifests (architecture D10), applied with `kubectl apply -f deploy/k8s/`. The numeric prefixes set the apply order: kubectl reads a directory's files alphabetically, and the Namespace must exist first. Plan and verification: [docs/avivops/phase-1/10-m6-plan.md](../../docs/avivops/phase-1/10-m6-plan.md).

| File | Object | Notes |
|---|---|---|
| `00-namespace.yaml` | Namespace `avivops` | |
| `10-serviceaccount.yaml` | ServiceAccount `avivops` | IAM principal for Secret Manager (Workload Identity Federation for GKE); no token mounted |
| `20-secretproviderclass.yaml` | SecretProviderClass `avivops-secrets` | Needs the cluster's Secret Manager add-on. Mounts 3 secrets as files |
| `30-deployment.yaml` | Deployment `avivops` | 1 replica, `Recreate`, non-root 10001, read-only root FS, probes on `/healthz`, grace 120 s |
| `40-service.yaml` | Service `avivops` (ClusterIP) | port 80 → 8080 |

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

## Restart, rotate, stop

- Restart (or pick up a rotated secret version): `kubectl -n avivops rollout restart deploy/avivops`. The old pod drains running reviews for up to 90 s; queued reviews are lost (D3).
- Stop paying for the pod: `kubectl delete -f deploy/k8s/`.

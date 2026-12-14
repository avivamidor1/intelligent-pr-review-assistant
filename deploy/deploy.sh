#!/usr/bin/env bash
# Deploy an image to GKE without changing whether AvivOps is paused or live (M8.5,
# docs/avivops/phase-1/12-m8-plan.md decision 3). Called by .github/workflows/deploy.yml, and
# the way to deploy by hand: never `kubectl apply -f deploy/k8s/` once CI has set a newer tag
# (it would roll the image back to the bootstrap tag in 30-deployment.yaml).
#
#   deploy/deploy.sh [--dry-run] <image>
#
#   <image>    us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:<12-hex commit SHA>
#   --dry-run  server-side dry run of every apply; changes nothing, starts no pod.
#
# 1. Read the state once: the Deployment's replicas (0 if absent) and whether the Ingress exists.
# 2. Apply every manifest except 30-deployment.yaml and 60-ingress.yaml.
# 3. Apply the Deployment with the new image (`kubectl set image --local`): one rollout, to
#    replicas 1 from the file. Never the file's own tag first.
# 4. Apply 60-ingress.yaml only if the Ingress already existed: never create or delete the LB.
# 5. Wait for the rollout; the readiness probe is GET /healthz, so the new image answers in the
#    cluster. Check the Deployment names the new image.
# 6. Paused before (replicas 0): scale back to 0, also if any step fails (EXIT trap).
#    Live before (replicas >= 1 and the Ingress): check https://…/healthz → 200 and an
#    unsigned webhook → 401.
# Needs kubectl with credentials for the cluster, and curl. bash 3.2-compatible (macOS).
set -euo pipefail

NAMESPACE=avivops
NAME=avivops
IMAGE_PATTERN='^us-central1-docker\.pkg\.dev/aviv-517610/avivops/avivops:[0-9a-f]{12}$'
URL=${AVIVOPS_URL:-https://api.avivops.com}
K8S_DIR="$(cd "$(dirname "$0")" && pwd)/k8s"
HTTPS_ATTEMPTS=${AVIVOPS_HTTPS_ATTEMPTS:-24}  # x 5 s: the LB can answer 502 briefly after Recreate
HTTPS_DELAY_S=${AVIVOPS_HTTPS_DELAY_S:-5}

dry_run=false
if [ "${1:-}" = "--dry-run" ]; then
    dry_run=true
    shift
fi
image=${1:?usage: deploy/deploy.sh [--dry-run] <image>}
[[ "$image" =~ $IMAGE_PATTERN ]] || { echo "deploy: not an avivops image tagged with a 12-hex commit SHA: $image" >&2; exit 2; }

log() { echo "deploy: $*"; }
summary() { [ -n "${GITHUB_STEP_SUMMARY:-}" ] && echo "$*" >>"$GITHUB_STEP_SUMMARY" || true; }

apply() {
    if $dry_run; then
        kubectl apply --dry-run=server "$@"
    else
        kubectl apply "$@"
    fi
}

# 1. State, read once (don't pause or resume by hand while a deploy runs).
replicas=$(kubectl -n "$NAMESPACE" get deployment "$NAME" --ignore-not-found -o jsonpath='{.spec.replicas}')
replicas=${replicas:-0}
ingress=$(kubectl -n "$NAMESPACE" get ingress "$NAME" --ignore-not-found -o name)
if [ "$replicas" -ge 1 ] && [ -n "$ingress" ]; then
    state=live
elif [ "$replicas" -eq 0 ]; then
    state=paused
else
    state=running-without-ingress
fi
log "state before: replicas=$replicas ingress=${ingress:-none} ($state); image=$image; dry_run=$dry_run"

# 6 (failure path first): a paused workload goes back to 0 whatever happens from here on.
restore_paused() {
    if [ "$replicas" -eq 0 ] && ! $dry_run; then
        log "restoring the paused state: replicas=0"
        kubectl -n "$NAMESPACE" scale deployment "$NAME" --replicas=0
    fi
}
trap restore_paused EXIT

# 2. Everything but the Deployment and the Ingress, in file order (the Namespace first).
for file in "$K8S_DIR"/*.yaml; do
    case "$(basename "$file")" in
        30-deployment.yaml | 60-ingress.yaml) continue ;;
    esac
    apply -f "$file"
done

# 3. The Deployment, with the new image. `set image` prints nothing (and exits 0) when the
# file already names this image (the bootstrap tag), so the file itself is applied then.
rendered=$(kubectl set image --local -f "$K8S_DIR/30-deployment.yaml" "$NAME=$image" -o yaml)
if [ -z "$rendered" ]; then
    grep -qE "^ +image: ${image}\$" "$K8S_DIR/30-deployment.yaml" \
        || { echo "deploy: kubectl set image --local rendered nothing" >&2; exit 1; }
    rendered=$(cat "$K8S_DIR/30-deployment.yaml")
fi
printf '%s\n' "$rendered" | apply -f -

# 4. The Ingress only if it was there.
if [ -n "$ingress" ]; then
    apply -f "$K8S_DIR/60-ingress.yaml"
else
    log "Ingress absent: not applied (the load balancer stays off)"
fi

if $dry_run; then
    log "dry run done; nothing was changed"
    exit 0
fi

# 5. The new image runs and passes its readiness probe (/healthz) in the cluster.
kubectl -n "$NAMESPACE" rollout status deployment "$NAME" --timeout=5m
running=$(kubectl -n "$NAMESPACE" get deployment "$NAME" -o jsonpath='{.spec.template.spec.containers[0].image}')
[ "$running" = "$image" ] || { echo "deploy: the Deployment names $running, not $image" >&2; exit 1; }
log "rollout done: $image is Ready"

# 6. Live: the public endpoint answers on the new pod.
if [ "$state" = live ]; then
    code=""
    for _ in $(seq 1 "$HTTPS_ATTEMPTS"); do
        code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "$URL/healthz" || true)
        [ "$code" = 200 ] && break
        sleep "$HTTPS_DELAY_S"
    done
    [ "$code" = 200 ] || { echo "deploy: $URL/healthz answered ${code:-nothing}, not 200" >&2; exit 1; }
    code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 -X POST "$URL/webhooks/github")
    [ "$code" = 401 ] || { echo "deploy: unsigned POST $URL/webhooks/github answered $code, not 401" >&2; exit 1; }
    log "public endpoint: /healthz 200, unsigned webhook 401"
fi

log "deployed $image; state after: $state"
summary "Deployed \`$image\` — state kept: **$state** (replicas before: $replicas, Ingress: ${ingress:-none})"

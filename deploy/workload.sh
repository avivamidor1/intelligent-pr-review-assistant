#!/usr/bin/env bash
# Pause, resume or read the state of the AvivOps workload on GKE (M9.2,
# docs/avivops/phase-1/13-m9-plan.md decision 4). The README's pause/resume commands as one
# tested script, used by .github/workflows/e2e.yml and by hand. It never changes the image:
# deploys go through deploy/deploy.sh.
#
#   deploy/workload.sh status
#   deploy/workload.sh resume [--dry-run]
#   deploy/workload.sh pause  [--dry-run]
#
# status  prints one word on stdout (details on stderr):
#           live    replicas >= 1 and the Ingress exists
#           paused  replicas 0 and no Ingress
#           break   anything in between (e.g. the Ingress with replicas 0)
#           absent  no Deployment (deploy with deploy/deploy.sh first)
# resume  apply 60-ingress.yaml, scale to 1, wait for the rollout, then wait for
#         https://…/healthz → 200 (AVIVOPS_HTTPS_ATTEMPTS x AVIVOPS_HTTPS_DELAY_S, 90 x 10 s =
#         15 min by default: a new Ingress took ~5½ min in M7) and check an unsigned webhook → 401.
#         Refuses when the Deployment doesn't exist.
# pause   delete the Ingress first (traffic and LB billing stop), then scale to 0. Both are
#         attempted even if one fails. `kubectl delete` waits until the Ingress object is gone,
#         i.e. until GKE's finalizer has removed the load balancer.
# --dry-run  server-side dry run of every change; no waits, no curl.
# Needs kubectl with credentials for the cluster, and curl. bash 3.2-compatible (macOS).
set -euo pipefail

NAMESPACE=avivops
NAME=avivops
URL=${AVIVOPS_URL:-https://api.avivops.com}
INGRESS_FILE="$(cd "$(dirname "$0")" && pwd)/k8s/60-ingress.yaml"
HTTPS_ATTEMPTS=${AVIVOPS_HTTPS_ATTEMPTS:-90}
HTTPS_DELAY_S=${AVIVOPS_HTTPS_DELAY_S:-10}

usage() { echo "usage: deploy/workload.sh status | resume [--dry-run] | pause [--dry-run]" >&2; exit 2; }
log() { echo "workload: $*" >&2; }
summary() { [ -n "${GITHUB_STEP_SUMMARY:-}" ] && echo "$*" >>"$GITHUB_STEP_SUMMARY" || true; }

command=${1:-}
dry_run=false
case "${2:-}" in
    "") ;;
    --dry-run) [ "$command" != status ] || usage; dry_run=true ;;
    *) usage ;;
esac
[ $# -le 2 ] || usage

# The state, read once. Empty replicas = no Deployment.
read_state() {
    replicas=$(kubectl -n "$NAMESPACE" get deployment "$NAME" --ignore-not-found -o jsonpath='{.spec.replicas}')
    ingress=$(kubectl -n "$NAMESPACE" get ingress "$NAME" --ignore-not-found -o name)
    if [ -z "$replicas" ]; then
        state=absent
    elif [ "$replicas" -ge 1 ] && [ -n "$ingress" ]; then
        state=live
    elif [ "$replicas" -eq 0 ] && [ -z "$ingress" ]; then
        state=paused
    else
        state=break
    fi
}

dry() { if $dry_run; then echo "--dry-run=server"; fi; }

case "$command" in
status)
    read_state
    image=""
    [ "$state" = absent ] || image=$(kubectl -n "$NAMESPACE" get deployment "$NAME" -o jsonpath='{.spec.template.spec.containers[0].image}')
    log "replicas=${replicas:-none} ingress=${ingress:-none} image=${image:-none} → $state"
    summary "Workload: **$state**, image \`${image:-none}\`"
    echo "$state"
    ;;

resume)
    read_state
    log "before: $state (replicas=${replicas:-none}, ingress=${ingress:-none}); dry_run=$dry_run"
    [ "$state" != absent ] || { log "no Deployment: deploy with deploy/deploy.sh first"; exit 1; }
    started=$SECONDS
    # shellcheck disable=SC2046 # $(dry) is empty or one word
    kubectl apply $(dry) -f "$INGRESS_FILE"
    # shellcheck disable=SC2046
    kubectl -n "$NAMESPACE" scale deployment "$NAME" --replicas=1 $(dry)
    if $dry_run; then
        log "dry run done; nothing was changed"
        exit 0
    fi
    kubectl -n "$NAMESPACE" rollout status deployment "$NAME" --timeout=5m
    log "pod Ready after $((SECONDS - started)) s; waiting for $URL/healthz (up to $((HTTPS_ATTEMPTS * HTTPS_DELAY_S)) s)"
    code=""
    for _ in $(seq 1 "$HTTPS_ATTEMPTS"); do
        code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "$URL/healthz" 2>/dev/null || true)
        [ "$code" = 200 ] && break
        sleep "$HTTPS_DELAY_S"
    done
    [ "$code" = 200 ] || { log "$URL/healthz answered ${code:-nothing}, not 200, after $((SECONDS - started)) s"; exit 1; }
    code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 -X POST "$URL/webhooks/github" || true)
    [ "$code" = 401 ] || { log "unsigned POST $URL/webhooks/github answered ${code:-nothing}, not 401"; exit 1; }
    log "live: /healthz 200 and unsigned webhook 401 after $((SECONDS - started)) s"
    summary "Resumed AvivOps (was **$state**): HTTPS answered after $((SECONDS - started)) s"
    ;;

pause)
    read_state
    log "before: $state (replicas=${replicas:-none}, ingress=${ingress:-none}); dry_run=$dry_run"
    failed=0
    # shellcheck disable=SC2046
    kubectl -n "$NAMESPACE" delete $(dry) -f "$INGRESS_FILE" --ignore-not-found --timeout=5m || failed=1
    if [ "$state" != absent ]; then
        # shellcheck disable=SC2046
        kubectl -n "$NAMESPACE" scale deployment "$NAME" --replicas=0 $(dry) || failed=1
    fi
    [ "$failed" = 0 ] || { log "pause incomplete: check with deploy/workload.sh status"; exit 1; }
    if $dry_run; then
        log "dry run done; nothing was changed"
        exit 0
    fi
    log "paused: Ingress deleted, replicas 0"
    summary "Paused AvivOps (was **$state**)"
    ;;

*) usage ;;
esac

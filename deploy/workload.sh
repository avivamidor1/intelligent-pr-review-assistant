#!/usr/bin/env bash
# Read, resume, pause or verify the AvivOps workload on GKE, through its Helm release (M16.1,
# docs/avivops/phase-2/10-m16-plan.md decision 5; first version M9.2). Used by
# .github/workflows/deploy.yml and e2e.yml, and by hand in an emergency. It never changes the
# image. The normal way to pause or resume is a PR changing `live` in
# deploy/helm/values-production.yaml (D22): the next deploy puts back what Git says.
#
#   deploy/workload.sh status | declared | verify
#   deploy/workload.sh resume [--dry-run]
#   deploy/workload.sh pause  [--dry-run]
#
# By hand, only from an up-to-date main: the release's values are kept, but the chart's
# templates come from this checkout.
#
# status    prints the cluster's state, one word on stdout (details on stderr):
#           live    replicas >= 1 and the Ingress exists
#           paused  replicas 0 and no Ingress
#           break   anything in between (e.g. the Ingress with replicas 0)
#           absent  no Deployment (nothing deployed yet)
# declared  prints what Git says, from values-production.yaml: live or paused. No cluster.
# verify    after a deploy: wait for the declared state. live: the stable-HTTPS wait below;
#           paused: until the Ingress is gone. Then the cluster must match Git.
# resume    helm upgrade with live=true (the Ingress and 1 pod; Helm waits for the pod and rolls
#           back if it isn't Ready), then wait until the public endpoint is stable:
#           AVIVOPS_STABLE_ROUNDS (3) rounds in a row, AVIVOPS_HTTPS_DELAY_S (10 s) apart, each
#           with https://…/healthz → 200 **and** an unsigned webhook → 401; any other answer
#           starts the count over. At most AVIVOPS_HTTPS_ATTEMPTS (90) rounds and
#           AVIVOPS_HTTPS_TIMEOUT_S (900 s) of wall-clock time, whichever comes first: a round
#           can take longer than its 10 s when curl waits for a timeout (a new Ingress took
#           4–6 min). One 200 isn't enough: while a new load balancer's routing spreads, one
#           request can reach the pod and the next the default backend (404), as in the first
#           CI E2E run (M9.7). Refuses when the Deployment doesn't exist.
# pause     helm upgrade with live=false, never rolled back (that would go back to live), then
#           wait until the Ingress object is gone, i.e. until GKE's finalizer has removed the
#           load balancer: Helm itself doesn't wait for deletions. If Helm fails (e.g. a release
#           left pending by a killed job), the Ingress is deleted and the Deployment scaled to 0
#           with kubectl, so the billing stops, and the script still exits 1: the release needs a
#           repair (runbook).
# --dry-run server-side dry run of the Helm upgrade; no waits, no curl, no fallback.
# Needs helm, kubectl with credentials for the cluster, and curl. bash 3.2-compatible (macOS).
set -euo pipefail

NAMESPACE=avivops
NAME=avivops
URL=${AVIVOPS_URL:-https://api.avivops.com}
HELM_DIR="$(cd "$(dirname "$0")" && pwd)/helm"
CHART="$HELM_DIR/avivops"
VALUES="$HELM_DIR/values-production.yaml"
HTTPS_ATTEMPTS=${AVIVOPS_HTTPS_ATTEMPTS:-90}
HTTPS_DELAY_S=${AVIVOPS_HTTPS_DELAY_S:-10}
STABLE_ROUNDS=${AVIVOPS_STABLE_ROUNDS:-3}
HTTPS_TIMEOUT_S=${AVIVOPS_HTTPS_TIMEOUT_S:-900}

usage() { echo "usage: deploy/workload.sh status | declared | verify | resume [--dry-run] | pause [--dry-run]" >&2; exit 2; }
log() { echo "workload: $*" >&2; }
summary() { [ -n "${GITHUB_STEP_SUMMARY:-}" ] && echo "$*" >>"$GITHUB_STEP_SUMMARY" || true; }

command=${1:-}
dry_run=false
case "${2:-}" in
    "") ;;
    --dry-run) case "$command" in resume | pause) dry_run=true ;; *) usage ;; esac ;;
    *) usage ;;
esac
[ $# -le 2 ] || usage

# The cluster's state, read once. Empty replicas = no Deployment.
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

# Git's state. Exactly one top-level `live: true` or `live: false`; a comment may follow.
read_declared() {
    local lines
    lines=$(grep -E '^live[[:space:]]*:' "$VALUES" || true)
    if [[ "$lines" =~ ^live:\ (true|false)([[:space:]]+#[^$'\n']*)?$ ]]; then
        if [ "${BASH_REMATCH[1]}" = true ]; then declared=live; else declared=paused; fi
    else
        log "expected exactly one 'live: true' or 'live: false' in $VALUES"
        exit 1
    fi
}

# set_live true|false DESCRIPTION [more helm flags]: the release's own values and image, with
# another `live`. --force-conflicts: also over a manual `kubectl scale` (D22).
set_live() {
    local live=$1 description=$2
    shift 2
    helm upgrade "$NAME" "$CHART" -n "$NAMESPACE" --reuse-values --set "live=$live" \
        --force-conflicts --description "$description" "$@" >&2
}

wait_stable_https() {
    local streak=0 health="" hook="" round wait_started=$SECONDS
    log "waiting for $URL to answer /healthz 200 and an unsigned webhook 401, $STABLE_ROUNDS rounds in a row (up to $HTTPS_ATTEMPTS rounds, $HTTPS_DELAY_S s apart)"
    for round in $(seq 1 "$HTTPS_ATTEMPTS"); do
        health=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "$URL/healthz" 2>/dev/null || true)
        hook=""
        if [ "$health" = 200 ]; then
            hook=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 -X POST "$URL/webhooks/github" 2>/dev/null || true)
        fi
        if [ "$health" = 200 ] && [ "$hook" = 401 ]; then
            streak=$((streak + 1))
            [ "$streak" -ge "$STABLE_ROUNDS" ] && break
        else
            if [ "$streak" -gt 0 ] || [ "$health" = 200 ]; then
                log "round $round: /healthz ${health:-nothing}, unsigned webhook ${hook:-not tried}; not stable yet, counting again"
            fi
            streak=0
        fi
        [ $((SECONDS - wait_started)) -lt "$HTTPS_TIMEOUT_S" ] || break
        sleep "$HTTPS_DELAY_S"
    done
    [ "$streak" -ge "$STABLE_ROUNDS" ] || {
        log "$URL not stable after $((SECONDS - wait_started)) s: last /healthz ${health:-nothing}, unsigned webhook ${hook:-not tried}"
        return 1
    }
    log "live: /healthz 200 and unsigned webhook 401, $STABLE_ROUNDS rounds in a row, after $((SECONDS - wait_started)) s"
}

# Succeeds at once when there is no Ingress.
wait_ingress_gone() {
    kubectl -n "$NAMESPACE" wait --for=delete "ingress/$NAME" --timeout=5m >&2 || {
        log "the Ingress is still there: the load balancer may still be up"
        return 1
    }
}

case "$command" in
status)
    read_state
    image=""
    [ "$state" = absent ] || image=$(kubectl -n "$NAMESPACE" get deployment "$NAME" -o jsonpath='{.spec.template.spec.containers[0].image}')
    log "replicas=${replicas:-none} ingress=${ingress:-none} image=${image:-none} → $state"
    summary "Workload: **$state**, image \`${image:-none}\`"
    echo "$state"
    ;;

declared)
    read_declared
    echo "$declared"
    ;;

verify)
    read_declared
    if [ "$declared" = live ]; then wait_stable_https; else wait_ingress_gone; fi
    read_state
    [ "$state" = "$declared" ] || {
        log "Git says $declared, the cluster is $state (replicas=${replicas:-none}, ingress=${ingress:-none})"
        exit 1
    }
    log "verified: $state, as declared in Git"
    summary "Workload: **$state**, as declared in Git"
    ;;

resume)
    read_state
    log "before: $state (replicas=${replicas:-none}, ingress=${ingress:-none}); dry_run=$dry_run"
    [ "$state" != absent ] || { log "no Deployment: deploy first (Actions → deploy → Run workflow)"; exit 1; }
    if $dry_run; then
        set_live true "resume (workload.sh)" --dry-run=server
        log "dry run done; nothing was changed"
        exit 0
    fi
    started=$SECONDS
    set_live true "resume (workload.sh)" --rollback-on-failure --wait --timeout 5m
    log "pod Ready after $((SECONDS - started)) s"
    wait_stable_https
    summary "Resumed AvivOps (was **$state**): HTTPS answered after $((SECONDS - started)) s"
    ;;

pause)
    read_state
    log "before: $state (replicas=${replicas:-none}, ingress=${ingress:-none}); dry_run=$dry_run"
    if $dry_run; then
        set_live false "pause (workload.sh)" --dry-run=server
        log "dry run done; nothing was changed"
        exit 0
    fi
    if set_live false "pause (workload.sh)" --wait --timeout 5m; then
        wait_ingress_gone || { log "pause incomplete: check with deploy/workload.sh status"; exit 1; }
        log "paused: Ingress deleted, replicas 0"
        summary "Paused AvivOps (was **$state**)"
        exit 0
    fi
    log "helm failed: pausing with kubectl instead, so the load balancer stops billing"
    failed=0
    kubectl -n "$NAMESPACE" delete ingress "$NAME" --ignore-not-found --timeout=5m >&2 || failed=1
    if [ "$state" != absent ]; then
        kubectl -n "$NAMESPACE" scale deployment "$NAME" --replicas=0 >&2 || failed=1
    fi
    if [ "$failed" = 0 ]; then
        log "paused with kubectl; the Helm release still needs a repair (helm history $NAME -n $NAMESPACE)"
        summary "Paused AvivOps with kubectl (was **$state**); **the Helm release needs a repair**"
    else
        log "pause incomplete: check with deploy/workload.sh status"
    fi
    exit 1
    ;;

*) usage ;;
esac

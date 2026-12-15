#!/usr/bin/env bash
# Container smoke test (M8.2, docs/avivops/phase-1/12-m8-plan.md decision 6): the M5.4 checks,
# automated. Runs the image as GKE does (non-root, read-only root filesystem, no capabilities,
# secrets as read-only files under /run/secrets/avivops/) with throwaway values, then checks
# the user, /healthz, an unsigned webhook, the read-only filesystem and a clean shutdown.
# Free and offline: no GitHub or Anthropic call is made, and no real secret is involved.
#
#   deploy/smoke-test.sh <image>        e.g. deploy/smoke-test.sh avivops:dev
set -euo pipefail

image=${1:?usage: deploy/smoke-test.sh <image>}
name="avivops-smoke-$$"
secrets=$(mktemp -d)

cleanup() {
    docker rm -f "$name" >/dev/null 2>&1 || true
    rm -rf "$secrets"
}
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    echo "--- container logs ---" >&2
    docker logs "$name" >&2 2>&1 || true
    exit 1
}

# Throwaway secrets, as files like the Secret Manager volume provides. World-readable on
# purpose: the container's UID 10001 must read them through the bind mount, and they're
# random values that exist only for this run.
openssl genrsa -out "$secrets/github-app.pem" 2048 2>/dev/null
openssl rand -hex 32 >"$secrets/webhook-secret"
printf 'sk-ant-smoke-%s\n' "$(openssl rand -hex 16)" >"$secrets/anthropic-api-key"
chmod 755 "$secrets"
chmod 644 "$secrets"/*

docker run -d --name "$name" \
    --read-only --cap-drop ALL --security-opt no-new-privileges \
    -p 127.0.0.1::8080 \
    -v "$secrets:/run/secrets/avivops:ro" \
    -e AVIVOPS_GITHUB_APP_CLIENT_ID=Iv23smoketest \
    -e AVIVOPS_ALLOWED_ACCOUNT_IDS=1 \
    -e AVIVOPS_WEBHOOK_SECRET_FILE=/run/secrets/avivops/webhook-secret \
    -e AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH=/run/secrets/avivops/github-app.pem \
    -e ANTHROPIC_API_KEY_FILE=/run/secrets/avivops/anthropic-api-key \
    "$image" >/dev/null

port=$(docker port "$name" 8080/tcp 2>/dev/null | head -n 1) || true
[ -n "$port" ] || fail "the container exited at once (no published port)"
url="http://$port"

# Startup: imports and building the review graph take a few seconds (up to ~60 s under
# emulation). Stop early if the container exits.
for _ in $(seq 1 60); do
    if curl -fsS "$url/healthz" >/dev/null 2>&1; then
        break
    fi
    [ "$(docker inspect -f '{{.State.Running}}' "$name")" = true ] || fail "the container exited during startup"
    sleep 1
done

[ "$(docker inspect -f '{{.Config.User}}' "$image")" = "10001:10001" ] || fail "the image's user isn't 10001:10001"
[ "$(docker exec "$name" id -u)" = 10001 ] || fail "the process doesn't run as UID 10001"
echo "ok: runs as UID 10001"

body=$(curl -fsS "$url/healthz") || fail "GET /healthz didn't answer 200"
[ "$body" = '{"status":"ok"}' ] || fail "GET /healthz answered $body"
echo "ok: GET /healthz -> 200 $body"

code=$(curl -sS -o /dev/null -w '%{http_code}' -X POST "$url/webhooks/github" \
    -H 'Content-Type: application/json' -H 'X-GitHub-Event: ping' --data '{}')
[ "$code" = 401 ] || fail "an unsigned POST /webhooks/github answered $code, not 401"
echo "ok: unsigned POST /webhooks/github -> 401"

if docker exec "$name" sh -c 'echo x >/app/smoke-write' 2>/dev/null; then
    fail "the root filesystem is writable"
fi
echo "ok: root filesystem is read-only"

# Clean shutdown: SIGTERM reaches Uvicorn (PID 1) and the lifespan drains the empty queue.
docker stop -t 30 "$name" >/dev/null
# The logs are read once into a variable, never piped into `grep -q`: with pipefail, grep -q
# exits at the first match and `docker logs`, still writing the lines after it, dies of
# SIGPIPE, which fails the check although the line is there (the M9.7 deploy failure;
# reproduced locally in 12 of 500 tries).
logs=$(docker logs "$name" 2>&1)
grep -qF '"worker queue stopped"' <<<"$logs" || fail "no 'worker queue stopped' log line after SIGTERM"
echo "ok: SIGTERM drains and stops (exit code $(docker inspect -f '{{.State.ExitCode}}' "$name"))"

# The throwaway secret values must never reach the logs.
for file in webhook-secret anthropic-api-key; do
    if grep -qF -- "$(cat "$secrets/$file")" <<<"$logs"; then
        fail "the $file value appears in the logs"
    fi
done
echo "ok: no secret value in the logs"

echo "smoke test passed: $image"

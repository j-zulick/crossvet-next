#!/usr/bin/env bash
# Build the container and check it the way docs/DEPLOY.md sets it up: .env copied from .env.example, then
# `docker compose up`. No provider key and no model call. Needs Docker with Compose, curl and openssl, and
# port 8787 free. Works in a temporary copy, so your own .env, image and volume are not touched.
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
unset COMPOSE_FILE COMPOSE_PROFILES COMPOSE_ENV_FILES  # use only the copied compose.yaml and .env
export COMPOSE_PROJECT_NAME="crossvet-smoke-$$"
base=http://127.0.0.1:8787

cd "$work"
cp -R "$root"/{Dockerfile,compose.yaml,pyproject.toml,README.md,LICENSE,.env.example,.dockerignore,src} .
sed -i.orig "s|image: crossvet:local|image: $COMPOSE_PROJECT_NAME|" compose.yaml

cleanup() {
  status=$?
  [ "$status" -eq 0 ] || docker compose logs --tail 40 2>/dev/null || true
  docker compose down --volumes --rmi local >/dev/null 2>&1 || true
  docker image rm "$COMPOSE_PROJECT_NAME" >/dev/null 2>&1 || true
  rm -rf "$work"
  exit "$status"
}
trap cleanup EXIT

pass() { echo "  pass  $1"; }
fail() { echo "  FAIL  $1"; exit 1; }
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
healthy() {
  for _ in $(seq 60); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q crossvet)" 2>/dev/null)" = healthy ] && return
    sleep 1
  done
  fail "the container did not become healthy in 60 s"
}

cp .env.example .env
docker compose build --quiet
pass "the image builds"

# exit status 2 is the server's own refusal; "sleep, then stop it" bounds the wait if it starts instead
(sleep 30; docker stop "$COMPOSE_PROJECT_NAME-no-token" >/dev/null 2>&1) &
status=0
out=$(docker run --rm --name "$COMPOSE_PROJECT_NAME-no-token" --env-file .env "$COMPOSE_PROJECT_NAME" 2>&1) || status=$?
[ "$status" -eq 2 ] || fail "without a CROSSVET_TOKEN it ended with status $status, not the refusal (2): $out"
grep -q CROSSVET_TOKEN <<<"$out" || fail "the refusal does not name CROSSVET_TOKEN: $out"
pass "without a CROSSVET_TOKEN it refuses to start and says why"

token=$(openssl rand -hex 16)
sed -i.orig "s|^CROSSVET_TOKEN=.*|CROSSVET_TOKEN=$token|" .env
docker compose up -d --quiet-pull
healthy
pass "it starts, and its health check passes"

[ "$(docker compose exec -T crossvet id -un)" = crossvet ] || fail "it does not run as the crossvet user"
pass "it runs as a non-root user"

[ "$(code "$base/health")" = 200 ] || fail "/health does not answer 200"
[ "$(code "$base/v1/models")" = 401 ] || fail "/v1/models answers without the token"
[ "$(code -H "Authorization: Bearer $token" "$base/v1/models")" = 200 ] || fail "/v1/models refuses the right token"
pass "requests need the token"

docker compose exec -T crossvet crossvet note "kept across an upgrade" >/dev/null
docker compose exec -T crossvet test -f /data/lab.db || fail "the notes were not written to the volume (/data)"
docker compose exec -T crossvet test -f /data/chat.db || fail "the log was not written to the volume (/data)"
docker compose down
docker compose up -d
healthy
docker compose exec -T crossvet crossvet notes | grep -q "kept across an upgrade" || fail "the notes are gone after the container was recreated"
pass "the log and notes are in the volume, and notes survive a new container"

docker compose exec -T crossvet crossvet backup /data/backup >/dev/null
docker compose exec -T crossvet sh -c 'cd /data/backup && sha256sum -c SHA256SUMS' >/dev/null
pass "backup writes copies that match their SHA-256 sums"
echo "the container passed every check"

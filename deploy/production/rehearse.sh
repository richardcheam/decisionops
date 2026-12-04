#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
app=${1:-decisionops-rehearsal-app:local}
web=${2:-decisionops-rehearsal-web:local}
mkdir -p "$root/runs"
scratch=$(mktemp -d "$root/runs/production-rehearsal.XXXXXX")
export DECISIONOPS_COMPOSE_PROJECT="decisionops-rehearsal-${scratch##*.}"
export DECISIONOPS_COMPOSE_PROJECT=${DECISIONOPS_COMPOSE_PROJECT,,}
export DECISIONOPS_REHEARSAL=1
export DECISIONOPS_PREVIEW_PORT=${DECISIONOPS_PREVIEW_PORT:-18180}
good_attempts=30
bad_web="decisionops-rehearsal-bad:$DECISIONOPS_COMPOSE_PROJECT"
bad_worker="decisionops-rehearsal-bad-worker:$DECISIONOPS_COMPOSE_PROJECT"
cd "$scratch"

cleanup() {
  local status=$?
  trap - EXIT
  if [[ -f .env.production ]]; then
    if ((status != 0)); then
      docker compose --project-directory "$PWD" -p "$DECISIONOPS_COMPOSE_PROJECT" -f deploy/production/compose.prod.yaml --env-file .env.production ps
      docker compose --project-directory "$PWD" -p "$DECISIONOPS_COMPOSE_PROJECT" -f deploy/production/compose.prod.yaml --env-file .env.production logs --tail=40
    fi
    docker compose --project-directory "$PWD" -p "$DECISIONOPS_COMPOSE_PROJECT" -f deploy/production/compose.prod.yaml --env-file .env.production down --volumes
  else
    DECISIONOPS_APP_IMAGE="$app" DECISIONOPS_WEB_IMAGE="$web" \
      docker compose --project-directory "$PWD" -p "$DECISIONOPS_COMPOSE_PROJECT" -f deploy/production/compose.prod.yaml --env-file runtime.env down --volumes
  fi
  docker image rm "$bad_web" "$bad_worker" >/dev/null 2>&1 || true
  rm -rf -- "$scratch"
  exit "$status"
}
trap cleanup EXIT

mkdir -p deploy/production
cp -- "$root/deploy/production/compose.prod.yaml" deploy/production/
cp -- "$root/deploy/production/release.sh" deploy/production/
umask 077
{
  printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)"
  printf 'COMMERCE_STAFF_PASSWORD=%s\n' "$(openssl rand -hex 24)"
} > runtime.env
export DECISIONOPS_APP_IMAGE="$app" DECISIONOPS_WEB_IMAGE="$web"
docker compose --project-directory "$PWD" -p "$DECISIONOPS_COMPOSE_PROJECT" -f deploy/production/compose.prod.yaml --env-file runtime.env config --quiet
unset DECISIONOPS_APP_IMAGE DECISIONOPS_WEB_IMAGE
DECISIONOPS_READY_ATTEMPTS=$good_attempts ./deploy/production/release.sh "$app" "$web" < runtime.env

compose=(docker compose --project-directory "$PWD" -p "$DECISIONOPS_COMPOSE_PROJECT" -f deploy/production/compose.prod.yaml --env-file .env.production)
url="http://127.0.0.1:$DECISIONOPS_PREVIEW_PORT"
curl --fail --silent --max-time 3 "$url/health" | jq -e '.status == "live"' >/dev/null
curl --fail --silent --max-time 3 "$url/" | grep -q '<title>'
staff_password=$(awk -F= '$1 == "COMMERCE_STAFF_PASSWORD" { print $2 }' runtime.env)
status=$(curl --silent --output /dev/null --write-out '%{http_code}' --max-time 3 \
  --user "operator:$staff_password" --header "Origin: $url" --header 'Content-Type: application/json' \
  --data '{}' "$url/api/cases/rehearsal-missing-case/investigate")
[[ "$status" == 404 ]]
echo "An authenticated same-origin browser mutation reached the application."

# Retain a good logical dump and restore into a fresh database in the disposable stack.
"${compose[@]}" exec -T database pg_dump -U decisionops -Fc decisionops > restore.dump
"${compose[@]}" exec -T database createdb -U decisionops restored
"${compose[@]}" exec -T database pg_restore -U decisionops -d restored --exit-on-error < restore.dump
query='SELECT version_num FROM alembic_version; SELECT count(*) FROM orders;'
source=$("${compose[@]}" exec -T database psql -U decisionops -d decisionops -Atqc "$query")
restored=$("${compose[@]}" exec -T database psql -U decisionops -d restored -Atqc "$query")
[[ "$source" == "$restored" ]]
echo "PostgreSQL logical restore preserved the migration revision and seeded order count."

mkdir failing
cat > failing/Dockerfile <<DOCKERFILE
FROM $web
COPY Caddyfile /etc/caddy/Caddyfile
DOCKERFILE
cat > failing/Caddyfile <<'CADDYFILE'
http://:8080 {
    respond /ready 503
}
CADDYFILE
docker build --tag "$bad_web" failing
if DECISIONOPS_READY_ATTEMPTS=8 ./deploy/production/release.sh "$app" "$bad_web" < runtime.env; then
  echo "The failing release was unexpectedly accepted." >&2
  exit 1
fi

grep -Fxq "DECISIONOPS_WEB_IMAGE=$web" .env.production
web_id=$("${compose[@]}" ps -q frontend)
[[ $(docker inspect --format '{{.Config.Image}}' "$web_id") == "$web" ]]
curl --fail --silent --max-time 3 "$url/ready" | jq -e '.status == "ready"' >/dev/null
[[ $("${compose[@]}" exec -T database psql -U decisionops -d decisionops -Atqc "$query") == "$source" ]]
echo "Rollback restored the previous web image and readiness, with the original database intact."

# Keep Alembic and the API importable while preventing one worker from ticking.
mkdir failing-worker
cat > failing-worker/Dockerfile <<DOCKERFILE
FROM $app
USER root
RUN rm /app/decisionops/agents/execution_worker.py
USER 10001
DOCKERFILE
docker build --tag "$bad_worker" failing-worker
if DECISIONOPS_READY_ATTEMPTS=8 ./deploy/production/release.sh "$bad_worker" "$web" < runtime.env; then
  echo "The release with a broken worker was unexpectedly accepted." >&2
  exit 1
fi
grep -Fxq "DECISIONOPS_APP_IMAGE=$app" .env.production
worker_id=$("${compose[@]}" ps -q worker)
[[ $(docker inspect --format '{{.Config.Image}} {{.State.Health.Status}}' "$worker_id") == "$app healthy" ]]
curl --fail --silent --max-time 3 "$url/ready" | jq -e '.status == "ready"' >/dev/null
echo "Rollback rejected the candidate with a broken worker and recovered worker health."

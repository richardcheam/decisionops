#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
mode=private
if [[ ${1:-} == --public ]]; then
  mode=public
  shift
fi
app=${1:-decisionops-rehearsal-app:local}
web=${2:-decisionops-rehearsal-web:local}
mkdir -p "$root/runs"
scratch=$(mktemp -d "$root/runs/production-rehearsal.XXXXXX")
export DECISIONOPS_COMPOSE_PROJECT="decisionops-rehearsal-${scratch##*.}"
export DECISIONOPS_COMPOSE_PROJECT=${DECISIONOPS_COMPOSE_PROJECT,,}
export DECISIONOPS_REHEARSAL=1
export DECISIONOPS_PREVIEW_PORT=${DECISIONOPS_PREVIEW_PORT:-18180}
export DECISIONOPS_REHEARSAL_HTTP_PORT=${DECISIONOPS_REHEARSAL_HTTP_PORT:-18180}
export DECISIONOPS_REHEARSAL_HTTPS_PORT=${DECISIONOPS_REHEARSAL_HTTPS_PORT:-18443}
good_attempts=30
bad_web="decisionops-rehearsal-bad:$DECISIONOPS_COMPOSE_PROJECT"
bad_worker="decisionops-rehearsal-bad-worker:$DECISIONOPS_COMPOSE_PROJECT"
cd "$scratch"

base_compose=(docker compose --project-directory "$PWD" -p "$DECISIONOPS_COMPOSE_PROJECT" -f deploy/production/compose.prod.yaml)
cleanup() {
  local status=$?
  trap - EXIT
  if [[ -f .env.production ]]; then
    if ((status != 0)); then
      "${base_compose[@]}" --env-file .env.production ps || true
      "${base_compose[@]}" --env-file .env.production logs --tail=40 || true
    fi
    "${base_compose[@]}" --env-file .env.production --profile '*' down --volumes || true
  else
    DECISIONOPS_APP_IMAGE="$app" DECISIONOPS_WEB_IMAGE="$web" \
      "${base_compose[@]}" --env-file runtime.env --profile '*' down --volumes || true
  fi
  docker image rm "$bad_web" "$bad_worker" >/dev/null 2>&1 || true
  rm -rf -- "$scratch"
  exit "$status"
}
trap cleanup EXIT
trap 'echo "Rehearsal failed at line $LINENO." >&2' ERR

mkdir -p deploy/production
cp -- "$root/deploy/production/compose.prod.yaml" deploy/production/
cp -- "$root/deploy/production/release.sh" deploy/production/
umask 077
printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)" > runtime.env
release=(./deploy/production/release.sh)
if [[ "$mode" == public ]]; then
  release+=(--public localhost)
  printf 'COMMERCE_PUBLIC_BEDROCK=1\nCOMMERCE_PUBLIC_DAILY_USD=%s\n' "${DECISIONOPS_REHEARSAL_DAILY_USD:-0}"
else
  printf 'COMMERCE_STAFF_PASSWORD=%s\n' "$(openssl rand -hex 24)"
fi >> runtime.env
DECISIONOPS_READY_ATTEMPTS=$good_attempts "${release[@]}" "$app" "$web" < runtime.env

compose=("${base_compose[@]}" --env-file .env.production)
probe=(curl --fail --silent --noproxy '*' --max-time 3)
if [[ "$mode" == public ]]; then
  url="https://localhost:$DECISIONOPS_REHEARSAL_HTTPS_PORT"
  http="http://localhost:$DECISIONOPS_REHEARSAL_HTTP_PORT"
  "${compose[@]}" exec -T frontend cat /data/caddy/pki/authorities/local/root.crt > rehearsal-ca.crt
  probe+=(--resolve "localhost:$DECISIONOPS_REHEARSAL_HTTPS_PORT:127.0.0.1" --cacert rehearsal-ca.crt)
  redirect=$("${probe[@]}" --resolve "localhost:$DECISIONOPS_REHEARSAL_HTTP_PORT:127.0.0.1" \
    --output /dev/null --write-out '%{response_code} %{redirect_url}' "$http/health?probe=1")
  [[ "$redirect" == "308 $url/health?probe=1" ]]
  "${compose[@]}" config --format json | jq -e '
    .networks.default.internal and .networks.app_egress.internal
      and .services.api.environment.AWS_EC2_METADATA_DISABLED == "true"
      and ([ .services[] | select(has("ports")) ] | length == 1
        and (.[0].ports | length == 2 and all(.[]; .host_ip == "127.0.0.1")))
  ' >/dev/null
  demo_status=$("${probe[@]}" "$url/status.json")
  jq -e '.status == "ready" and .mode == "fallback"' <<< "$demo_status" >/dev/null
  if [[ ${DECISIONOPS_REHEARSAL_DAILY_USD:-0} == 0 ]]; then
    jq -e '.reason == "spend_limit"' <<< "$demo_status" >/dev/null
  fi
  "${probe[@]}" --max-time 30 --dump-header session.headers --cookie-jar session.cookies \
    --header "Origin: $url" --header 'Content-Type: application/json' --data '{}' "$url/demo-api/session" > /dev/null
  grep -Ei '^set-cookie:.*secure' session.headers | grep -qi 'httponly'
  "${probe[@]}" --cookie session.cookies "$url/api/session" > /dev/null
  "${probe[@]}" --cookie session.cookies "$url/customer-api/session" > /dev/null
  echo "HTTPS, redirect, published ports and the secure visitor cookie passed."
  if [[ -n ${DECISIONOPS_PUBLIC_REHEARSAL_HOOK:-} ]]; then
    hook=$DECISIONOPS_PUBLIC_REHEARSAL_HOOK
    [[ "$hook" == /* && -x "$hook" ]] || { echo "Use an absolute executable path for the rehearsal hook." >&2; exit 2; }
    "$hook" "$url" "$scratch/rehearsal-ca.crt"
  fi
else
  url="http://127.0.0.1:$DECISIONOPS_PREVIEW_PORT"
  staff_password=$(awk -F= '$1 == "COMMERCE_STAFF_PASSWORD" { print $2 }' runtime.env)
  status=$(curl --silent --output /dev/null --write-out '%{http_code}' --max-time 3 \
    --user "operator:$staff_password" --header "Origin: $url" --header 'Content-Type: application/json' \
    --data '{}' "$url/api/cases/rehearsal-missing-case/investigate")
  [[ "$status" == 404 ]]
  echo "An authenticated same-origin browser mutation reached the application."
fi
"${probe[@]}" "$url/health" | jq -e '.status == "live"' >/dev/null
"${probe[@]}" "$url/" | grep -q '<title>'

# Retain a good logical dump and restore into a fresh database in the disposable stack.
# Visitor sandbox schemas and the workers' temporary graph schemas (commerce_graph_*, commerce_adaptive_graph_*) come and
# go while the public rehearsal runs; a dump that lists one and finds it dropped fails ("schema
# does not exist"). They hold no business data to restore.
"${compose[@]}" exec -T database pg_dump -U decisionops -Fc --exclude-schema='visitor_*' --exclude-schema='commerce_*graph_*' decisionops > restore.dump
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
{
    admin off
    http_port 8080
    https_port 8443
    auto_https disable_redirects
    skip_install_trust
}
{$DECISIONOPS_CADDY_SITE:http://:8080} {
    {$DECISIONOPS_CADDY_TLS}
    respond /ready 503
}
CADDYFILE
docker build --tag "$bad_web" failing
if DECISIONOPS_READY_ATTEMPTS=8 "${release[@]}" "$app" "$bad_web" < runtime.env; then
  echo "The failing release was unexpectedly accepted." >&2
  exit 1
fi

grep -Fxq "DECISIONOPS_WEB_IMAGE=$web" .env.production
web_id=$("${compose[@]}" ps -q frontend)
[[ $(docker inspect --format '{{.Config.Image}}' "$web_id") == "$web" ]]
"${probe[@]}" "$url/ready" | jq -e '.status == "ready"' >/dev/null
if [[ "$mode" == public ]]; then
  "${compose[@]}" exec -T frontend cat /data/caddy/pki/authorities/local/root.crt | cmp -s rehearsal-ca.crt -
  "${probe[@]}" --cookie session.cookies "$url/api/session" > /dev/null
fi
[[ $("${compose[@]}" exec -T database psql -U decisionops -d decisionops -Atqc "$query") == "$source" ]]
echo "Rollback restored the previous web image and readiness, with the original database intact."

# Keep Alembic and the API importable while preventing one worker from ticking.
mkdir failing-worker
worker_module=execution_worker
worker_service=worker
if [[ "$mode" == public ]]; then
  worker_module=sandbox_worker
  worker_service=staff-investigator
fi
cat > failing-worker/Dockerfile <<DOCKERFILE
FROM $app
USER root
RUN rm /app/decisionops/agents/$worker_module.py
USER 10001
DOCKERFILE
docker build --tag "$bad_worker" failing-worker
if DECISIONOPS_READY_ATTEMPTS=8 "${release[@]}" "$bad_worker" "$web" < runtime.env; then
  echo "The release with a broken worker was unexpectedly accepted." >&2
  exit 1
fi
grep -Fxq "DECISIONOPS_APP_IMAGE=$app" .env.production
worker_id=$("${compose[@]}" ps -q "$worker_service")
[[ $(docker inspect --format '{{.Config.Image}} {{.State.Health.Status}}' "$worker_id") == "$app healthy" ]]
"${probe[@]}" "$url/ready" | jq -e '.status == "ready"' >/dev/null
echo "Rollback rejected the candidate with a broken worker and recovered worker health."

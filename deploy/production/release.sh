#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
if [[ ${1:-} == --require-sha ]]; then
  [[ ${2:-} =~ ^[a-f0-9]{40}$ && $(git rev-parse HEAD) == "$2" ]] || {
    echo "Install the reviewed release checkout on the host first." >&2
    exit 1
  }
  shift 2
fi
active=.env.production
previous=.env.production-previous
project=${DECISIONOPS_COMPOSE_PROJECT:-decisionops-production}
port=${DECISIONOPS_PREVIEW_PORT:-8180}

compose() {
  local env_file=$1
  shift
  docker compose --project-directory "$PWD" -p "$project" -f deploy/production/compose.prod.yaml --env-file "$env_file" "$@"
}

ready() {
  local attempt page asset
  for ((attempt=0; attempt<${DECISIONOPS_READY_ATTEMPTS:-30}; attempt++)); do
    if curl --fail --silent --max-time 3 "http://127.0.0.1:$port/ready" |
      jq -e '.status == "ready"' >/dev/null &&
      page=$(curl --fail --silent --max-time 3 "http://127.0.0.1:$port/") &&
      asset=$(sed -nE 's#.*src="(/assets/[A-Za-z0-9._-]+[.]js)".*#\1#p' <<< "$page") &&
      [[ -n "$asset" ]] &&
      curl --fail --silent --max-time 3 --head "http://127.0.0.1:$port$asset" |
        grep -qi '^content-type:.*javascript'; then
      return 0
    fi
    sleep 2
  done
  return 1
}

start() {
  compose "$1" up -d --no-deps --force-recreate --wait --wait-timeout 60 api worker staff-investigator frontend
}

check_release() {
  local current head
  current=$(compose "$1" exec -T database psql -U decisionops -d decisionops -Atqc 'SELECT version_num FROM alembic_version')
  head=$(compose "$1" run --rm --no-deps migrate alembic heads | awk 'NF { print $1 }')
  if [[ -z "$current" || "$current" != "$head" ]]; then
    echo "Schema differs from the release. Review compatibility and use the schema rollout steps." >&2
    return 1
  fi
}

exec 9>.env.production-lock
flock -n 9 || { echo "Another release is in progress." >&2; exit 1; }

candidate=$(mktemp .env.production-candidate.XXXXXX)
switching=0
cleanup() {
  local status=$?
  trap - EXIT
  if [[ "$switching" == 1 && -f "$candidate" ]]; then
    if [[ -f "$active" ]]; then
      if start "$active" && ready; then
        echo "Previous release restored." >&2
      else
        echo "Previous release failed readiness. Inspect services and follow recovery steps." >&2
      fi
    else
      compose "$candidate" stop api worker staff-investigator frontend || true
    fi
  fi
  rm -f -- "$candidate"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

if [[ ${1:-} == --rollback && $# -eq 1 ]]; then
  [[ -f "$active" && -f "$previous" ]] || { echo "There is no previous release." >&2; exit 1; }
  cp -- "$previous" "$candidate"
else
  [[ $# -eq 2 ]] || { echo "Usage: release.sh APP_IMAGE WEB_IMAGE < runtime.env" >&2; exit 2; }
  # Only accept a single simple assignment for each expected secret. Do not source it.
  awk -F= '
    { if (NF != 2 || $2 !~ /^[[:xdigit:]]+$/ || length($2) < 32) exit 1 }
    $1 == "POSTGRES_PASSWORD"       { if (++database > 1) exit 1; print; next }
    $1 == "COMMERCE_STAFF_PASSWORD" { if (++staff > 1) exit 1; print; next }
    { exit 1 }
    END { if (database != 1 || staff != 1) exit 1 }
  ' > "$candidate" || { echo "Expected two unique hexadecimal password assignments." >&2; exit 2; }
  for image in "$@"; do
    [[ "$image" =~ ^[a-z0-9][a-z0-9./_:-]+(@sha256:[a-f0-9]{64})?$ ]] || exit 2
    if [[ "$image" != *@sha256:* ]] &&
      [[ ${DECISIONOPS_REHEARSAL:-0} != 1 || "$image" != decisionops-rehearsal-*:* ]]; then
      echo "Release images must be pinned by digest." >&2
      exit 2
    fi
  done
  printf 'DECISIONOPS_APP_IMAGE=%s\nDECISIONOPS_WEB_IMAGE=%s\n' "$1" "$2" >> "$candidate"
fi

if [[ -f "$active" ]] && ! cmp -s <(awk '/^POSTGRES_PASSWORD=/' "$active") <(awk '/^POSTGRES_PASSWORD=/' "$candidate"); then
  echo "Rotate PostgreSQL credentials separately before changing the release secret." >&2
  exit 1
fi

if [[ ${DECISIONOPS_REHEARSAL:-0} != 1 ]]; then
  compose "$candidate" pull database api frontend
fi
compose "$candidate" up -d --wait --wait-timeout 60 database
if [[ -f "$active" ]]; then
  check_release "$candidate"
else
  compose "$candidate" run --rm --no-deps migrate
fi

switching=1
if start "$candidate" && ready; then
  if [[ -f "$active" ]]; then
    install -m 600 -- "$active" "$previous"
  fi
  mv -f -- "$candidate" "$active"
  switching=0
  echo "Release ready."
  exit 0
fi

echo "Candidate failed readiness." >&2
exit 1

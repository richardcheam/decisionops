#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"

usage() {
  cat <<'HELP'
Usage:
  release.sh [--require-sha SHA] [--public <static-ip>.sslip.io] APP_IMAGE WEB_IMAGE < runtime.env
  release.sh --rollback

First deployment applies database migrations. Subsequent promotions and rollbacks
require the installed database revision to match the selected image.
HELP
}

if [[ ${1:-} == --help ]]; then
  usage
  exit 0
fi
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
private_port=${DECISIONOPS_PREVIEW_PORT:-8180}
public_http_port=${DECISIONOPS_REHEARSAL_HTTP_PORT:-18180}
public_https_port=${DECISIONOPS_REHEARSAL_HTTPS_PORT:-18443}

# Compose otherwise gives inherited shell variables precedence over the release file.
unset COMPOSE_PROFILES DECISIONOPS_APP_IMAGE DECISIONOPS_WEB_IMAGE DECISIONOPS_PREVIEW_PORT DECISIONOPS_ORIGIN \
  DECISIONOPS_BIND_ADDRESS DECISIONOPS_HTTP_PORT DECISIONOPS_HTTPS_PORT DECISIONOPS_CADDY_SITE \
  DECISIONOPS_CADDY_TLS DECISIONOPS_CADDY_REDIRECT_SITE DECISIONOPS_APP_EGRESS_INTERNAL \
  POSTGRES_PASSWORD COMMERCE_STAFF_PASSWORD COMMERCE_PUBLIC_DEMO COMMERCE_SANDBOX_CLIENT_HEADER \
  COMMERCE_PUBLIC_BEDROCK COMMERCE_PUBLIC_DAILY_USD COMMERCE_PUBLIC_MONTHLY_USD \
  AWS_EC2_METADATA_DISABLED LANGFUSE_BASE_URL LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY \
  LANGFUSE_SAMPLE_RATE COMMERCE_SHOWCASE COMMERCE_SHOWCASE_PASSWORD COMMERCE_SHOWCASE_MODE \
  COMMERCE_APPROVAL_LINK_SECRET COMMERCE_INTEGRATION_SECRET

compose() {
  local env_file=$1
  shift
  DECISIONOPS_PREVIEW_PORT="$private_port" \
    docker compose --project-directory "$PWD" -p "$project" -f deploy/production/compose.prod.yaml --env-file "$env_file" "$@"
}

setting() {
  awk -F= -v key="$2" '$1 == key { print substr($0, length(key) + 2) }' "$1"
}

app_services() {
  services=(api reranker staff-investigator frontend)
  if [[ $(setting "$1" COMMERCE_PUBLIC_DEMO) != 1 ]]; then
    services+=(worker)
  fi
  if [[ $(setting "$1" COMMERCE_SHOWCASE) == 1 ]]; then
    services+=(showcase-api agent-mcp webhook-worker showcase-investigator showcase-worker)
  fi
}

ready() {
  local env_file=$1 origin host https_port attempt page asset tls
  local -a probe=(curl --fail --silent --noproxy '*' --max-time 3)
  origin=$(setting "$env_file" DECISIONOPS_ORIGIN)
  origin=${origin:-http://127.0.0.1:$private_port}
  tls=$(setting "$env_file" DECISIONOPS_CADDY_TLS)
  if [[ "$origin" == https://* ]]; then
    host=${origin#https://}
    host=${host%%:*}
    https_port=$(setting "$env_file" DECISIONOPS_HTTPS_PORT)
    probe+=(--resolve "$host:$https_port:127.0.0.1")
    if [[ "$tls" == 'tls internal' ]]; then
      probe+=(--cacert "$probe_ca")
    fi
  fi
  for ((attempt=0; attempt<${DECISIONOPS_READY_ATTEMPTS:-30}; attempt++)); do
    if [[ "$tls" == 'tls internal' ]]; then
      compose "$env_file" exec -T frontend cat /data/caddy/pki/authorities/local/root.crt > "$probe_ca" 2>/dev/null || true
    fi
    if "${probe[@]}" "$origin/ready" |
      jq -e '.status == "ready"' >/dev/null &&
      page=$("${probe[@]}" "$origin/") &&
      asset=$(sed -nE 's#.*src="(/assets/[A-Za-z0-9._-]+[.]js)".*#\1#p' <<< "$page") &&
      [[ -n "$asset" ]] &&
      "${probe[@]}" --head "$origin$asset" |
        grep -qi '^content-type:.*javascript'; then
      return 0
    fi
    sleep 2
  done
  return 1
}

start() {
  local -a services
  local wait_timeout=60
  app_services "$1"
  # Five more services start together with the owner showcase; allow them time to become healthy.
  if [[ $(setting "$1" COMMERCE_SHOWCASE) == 1 ]]; then wait_timeout=150; fi
  compose "$1" up -d --no-deps --force-recreate --wait --wait-timeout "$wait_timeout" "${services[@]}"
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
probe_ca=$candidate.ca
switching=0
cleanup() {
  local status=$?
  local -a services
  trap - EXIT
  if [[ "$switching" == 1 && -f "$candidate" ]]; then
    if [[ -f "$active" ]]; then
      if start "$active" && ready "$active"; then
        echo "Previous release restored." >&2
      else
        echo "Previous release failed readiness. Inspect services and follow recovery steps." >&2
      fi
    else
      app_services "$candidate"
      compose "$candidate" stop "${services[@]}" || true
    fi
  fi
  rm -f -- "$candidate" "$probe_ca"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

public_host=
if [[ ${1:-} == --public ]]; then
  public_host=${2:-}
  if [[ ${DECISIONOPS_REHEARSAL:-0} == 1 ]]; then
    [[ "$public_host" == localhost ]] || exit 2
  elif [[ "$public_host" =~ ^((0|[1-9][0-9]{0,2})\.){4}sslip\.io$ ]]; then
    IFS=. read -r -a host_parts <<< "$public_host"
    for octet in "${host_parts[@]:0:4}"; do
      ((octet <= 255)) || { echo "Invalid public IPv4 hostname." >&2; exit 2; }
    done
  else
    echo "Expected a hostname of the form <static-ip>.sslip.io." >&2
    exit 2
  fi
  shift 2
fi

if [[ ${1:-} == --rollback && $# -eq 1 ]]; then
  [[ -z "$public_host" ]] || exit 2
  [[ -f "$active" && -f "$previous" ]] || { echo "There is no previous release." >&2; exit 1; }
  cp -- "$previous" "$candidate"
else
  [[ $# -eq 2 ]] || { usage >&2; exit 2; }
  for image in "$@"; do
    [[ "$image" =~ ^[a-z0-9][a-z0-9./_:-]+(@sha256:[a-f0-9]{64})?$ ]] || exit 2
    if [[ "$image" != *@sha256:* ]] &&
      [[ ${DECISIONOPS_REHEARSAL:-0} != 1 || "$image" != decisionops-rehearsal-*:* ]]; then
      echo "Release images must be pinned by digest." >&2
      exit 2
    fi
  done
  # Accept literal assignments for the active mode. Never source the runtime file.
  awk -F= -v public_host="$public_host" '
    NF != 2 || seen[$1]++ { exit 1 }
    $1 == "POSTGRES_PASSWORD" && $2 ~ /^[[:xdigit:]]+$/ && length($2) >= 32 { print; next }
    !public_host && $1 == "COMMERCE_STAFF_PASSWORD" && $2 ~ /^[[:xdigit:]]+$/ && length($2) >= 32 { print; next }
    !public_host { exit 1 }
    $1 == "COMMERCE_PUBLIC_BEDROCK" && $2 ~ /^[01]$/ { print; next }
    $1 ~ /^COMMERCE_PUBLIC_(DAILY|MONTHLY)_USD$/ && $2 ~ /^[0-9]+([.][0-9]+)?$/ { print; next }
    $1 == "COMMERCE_SHOWCASE" && $2 == "1" { print; next }
    $1 == "COMMERCE_SHOWCASE_MODE" && ($2 == "rules" || $2 == "bedrock") { print; next }
    $1 ~ /^(COMMERCE_SHOWCASE_PASSWORD|COMMERCE_APPROVAL_LINK_SECRET|COMMERCE_INTEGRATION_SECRET)$/ && $2 ~ /^[[:xdigit:]]+$/ && length($2) >= 32 { print; next }
    $1 == "LANGFUSE_BASE_URL" && $2 == "https://cloud.langfuse.com" { print; next }
    $1 == "LANGFUSE_PUBLIC_KEY" && $2 ~ /^pk-lf-[[:alnum:]-]+$/ { print; next }
    $1 == "LANGFUSE_SECRET_KEY" && $2 ~ /^sk-lf-[[:alnum:]-]+$/ { print; next }
    $1 == "LANGFUSE_SAMPLE_RATE" && $2 ~ /^(0([.][0-9]+)?|1([.]0+)?)$/ { print; next }
    { exit 1 }
    END {
      if (!seen["POSTGRES_PASSWORD"] || (!public_host && !seen["COMMERCE_STAFF_PASSWORD"])) exit 1
      keys = seen["LANGFUSE_BASE_URL"] + seen["LANGFUSE_PUBLIC_KEY"] + seen["LANGFUSE_SECRET_KEY"]
      if ((keys && keys != 3) || (seen["LANGFUSE_SAMPLE_RATE"] && !keys)) exit 1
      # The owner showcase needs all three secrets, and the secrets mean nothing without it.
      secrets = seen["COMMERCE_SHOWCASE_PASSWORD"] + seen["COMMERCE_APPROVAL_LINK_SECRET"] + seen["COMMERCE_INTEGRATION_SECRET"]
      if (seen["COMMERCE_SHOWCASE"] ? secrets != 3 : (secrets || seen["COMMERCE_SHOWCASE_MODE"])) exit 1
    }
  ' > "$candidate" || { echo "Invalid runtime environment assignments for the selected release mode." >&2; exit 2; }
  printf 'DECISIONOPS_APP_IMAGE=%s\nDECISIONOPS_WEB_IMAGE=%s\n' "$1" "$2" >> "$candidate"
  if [[ -z "$public_host" ]]; then
    [[ "$private_port" =~ ^[0-9]{1,5}$ ]] || exit 2
    printf 'COMPOSE_PROFILES=private\nDECISIONOPS_ORIGIN=http://127.0.0.1:%s\nDECISIONOPS_HTTP_PORT=%s\n' \
      "$private_port" "$private_port" >> "$candidate"
  else
    bind_address=0.0.0.0
    http_port=80
    https_port=443
    origin="https://$public_host"
    tls=''
    app_egress_internal=false
    bedrock=$(setting "$candidate" COMMERCE_PUBLIC_BEDROCK)
    if [[ ${DECISIONOPS_REHEARSAL:-0} == 1 ]]; then
      bind_address=127.0.0.1
      http_port=$public_http_port
      https_port=$public_https_port
      [[ "$http_port" =~ ^[0-9]{1,5}$ && "$https_port" =~ ^[0-9]{1,5}$ ]] || exit 2
      origin="$origin:$https_port"
      tls='tls internal'
      app_egress_internal=true
      [[ -z $(setting "$candidate" LANGFUSE_BASE_URL) ]] || exit 2
    fi
    if [[ -z "$bedrock" ]]; then
      bedrock=1
      if [[ ${DECISIONOPS_REHEARSAL:-0} == 1 ]]; then
        bedrock=0
      fi
      printf 'COMMERCE_PUBLIC_BEDROCK=%s\n' "$bedrock" >> "$candidate"
    fi
    if [[ $(setting "$candidate" COMMERCE_SHOWCASE) == 1 ]]; then
      printf 'COMPOSE_PROFILES=showcase\n' >> "$candidate"
    fi
    metadata_disabled=true
    if [[ ( "$bedrock" == 1 || $(setting "$candidate" COMMERCE_SHOWCASE_MODE) == bedrock ) && ${DECISIONOPS_REHEARSAL:-0} != 1 ]]; then
      metadata_disabled=false
    fi
    {
      printf 'COMMERCE_PUBLIC_DEMO=1\nCOMMERCE_SANDBOX_CLIENT_HEADER=X-DecisionOps-Client-IP\n'
      printf 'DECISIONOPS_ORIGIN=%s\nDECISIONOPS_BIND_ADDRESS=%s\n' "$origin" "$bind_address"
      printf 'DECISIONOPS_HTTP_PORT=%s\nDECISIONOPS_HTTPS_PORT=%s\n' "$http_port" "$https_port"
      printf 'DECISIONOPS_CADDY_SITE=https://%s:8443\nDECISIONOPS_CADDY_REDIRECT_SITE=http://%s:8080\n' "$public_host" "$public_host"
      printf 'DECISIONOPS_CADDY_TLS=%s\n' "$tls"
      printf 'DECISIONOPS_APP_EGRESS_INTERNAL=%s\n' "$app_egress_internal"
      printf 'AWS_EC2_METADATA_DISABLED=%s\n' "$metadata_disabled"
    } >> "$candidate"
  fi
fi

if [[ -f "$active" && $(setting "$active" COMMERCE_PUBLIC_DEMO) != "$(setting "$candidate" COMMERCE_PUBLIC_DEMO)" ]]; then
  echo "Use a fresh deployment for a different release mode." >&2
  exit 1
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
if [[ $(setting "$candidate" COMMERCE_SHOWCASE) == 1 ]]; then
  # The owner's showcase store has its own schema: create it, migrate it and seed it once.
  compose "$candidate" run --rm --no-deps showcase-setup
fi

switching=1
if start "$candidate" && ready "$candidate"; then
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

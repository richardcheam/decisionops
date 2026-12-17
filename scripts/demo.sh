#!/usr/bin/env bash
# One entry point for the loopback-only fictional shop.
set -euo pipefail
cd "$(dirname "$0")/.."

# Read only local demo settings. Treat values as text and keep shell overrides.
demo_env=${COMMERCE_DEMO_ENV:-.env}
if [[ -f "$demo_env" ]]; then
  while IFS='=' read -r key value || [[ -n "$key" ]]; do
    case "$key" in
      COMMERCE_DEMO_PROJECT|COMMERCE_DEMO_PORT|COMMERCE_DEMO_MCP_PORT|COMMERCE_DEMO_MODE|COMMERCE_DEMO_PASSWORD|\
      COMMERCE_HELPER_PASSWORD|COMMERCE_CUSTOMER_CAMILLE_PASSWORD|COMMERCE_CUSTOMER_ALEX_PASSWORD|\
      COMMERCE_LLM_MODEL|COMMERCE_OLLAMA_MODEL_DIR|COMMERCE_OLLAMA_IMAGE|COMMERCE_POLICY_RERANKER_DIR)
        if [[ -z "${!key+x}" ]]; then
          value=${value%$'\r'}
          export "$key=$value"
        fi
        ;;
    esac
  done < "$demo_env"
fi

command_name="${1:-start}"
project="${COMMERCE_DEMO_PROJECT:-decisionops}"
export COMMERCE_DEMO_PORT="${COMMERCE_DEMO_PORT:-8133}"
export COMMERCE_DEMO_ORIGIN="http://127.0.0.1:$COMMERCE_DEMO_PORT,http://localhost:$COMMERCE_DEMO_PORT"
# Secrets for approval links and signed integrations. Generated once, kept in a git-ignored file
# (mode 600), so keys and webhook secrets survive a restart. Fictional data only.
secrets_file="${COMMERCE_DEMO_SECRETS:-.demo-secrets}"
ensure_secrets() {
  if [[ ! -f "$secrets_file" ]]; then
    (umask 077
     printf 'COMMERCE_APPROVAL_LINK_SECRET=%s\nCOMMERCE_INTEGRATION_SECRET=%s\n' \
       "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > "$secrets_file")
  fi
  local key value
  while IFS='=' read -r key value || [[ -n "$key" ]]; do
    case "$key" in
      COMMERCE_APPROVAL_LINK_SECRET|COMMERCE_INTEGRATION_SECRET)
        if [[ -z "${!key+x}" ]]; then export "$key=${value%$'\r'}"; fi ;;
    esac
  done < "$secrets_file"
}
ensure_secrets

app=(docker compose --env-file /dev/null -p "$project" -f compose.yaml)
origin="http://127.0.0.1:$COMMERCE_DEMO_PORT"

stage() {
  printf '\n==> %s\n' "$1"
}

warm_model() {
  "${app[@]}" run --rm --no-deps -T --entrypoint python api - \
    "$COMMERCE_OLLAMA_URL" "$COMMERCE_LLM_MODEL" <<'PYTHON'
import json
import sys
from urllib.request import Request, urlopen

url, model = sys.argv[1:]
payload = json.dumps({"model": model, "messages": [], "stream": False}).encode()
with urlopen(Request(url + "/api/chat", data=payload,
                     headers={"Content-Type": "application/json"}), timeout=35) as response:
    if not json.load(response).get("done"):
        raise SystemExit("Ollama did not finish loading the model")
PYTHON
}

health() {
  curl --noproxy '*' --fail --silent --show-error --retry 5 --retry-delay 1 --max-time 5 "$origin/health"
  echo
}

start_service() {
  local service="$1" label="$2" timeout="$3"
  shift 3
  stage "Starting $label"
  if ! "${app[@]}" up -d --no-build --wait --wait-timeout "$timeout" "$@" "$service"; then
    printf '%s did not start. Check the Docker output above.\n' "$label" >&2
    return 1
  fi
  printf '    %s\n' "$label running"
}

configure_bedrock() {
  local key value
  if [[ -f "$demo_env" ]]; then
    while IFS='=' read -r key value || [[ -n "$key" ]]; do
      case "$key" in
        AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AWS_SESSION_TOKEN|AWS_REGION|\
        LANGFUSE_BASE_URL|LANGFUSE_HOST|LANGFUSE_PUBLIC_KEY|LANGFUSE_SECRET_KEY|LANGFUSE_REDACT_FREE_TEXT)
          if [[ -z "${!key+x}" ]]; then
            value=${value%$'\r'}
            if [[ "$value" == \"*\" || "$value" == \'*\' ]]; then
              value=${value:1:${#value}-2}
            fi
            export "$key=$value"
          fi ;;
      esac
    done < "$demo_env"
  fi
  if [[ ${AWS_REGION:-eu-north-1} != eu-north-1 ]]; then
    echo "Bedrock demo expects AWS_REGION=eu-north-1." >&2
    return 2
  fi
  export COMMERCE_BEDROCK_ACCESS_KEY_ID="${AWS_ACCESS_KEY_ID:-}"
  export COMMERCE_BEDROCK_SECRET_ACCESS_KEY="${AWS_SECRET_ACCESS_KEY:-}"
  export COMMERCE_BEDROCK_SESSION_TOKEN="${AWS_SESSION_TOKEN:-}"
  export COMMERCE_DEMO_NETWORK_INTERNAL=false
  # A network made earlier (for example by `reset`, which starts only the database) keeps its old
  # "internal" setting and would block Bedrock. Remove it; volumes and data are kept.
  if [[ "$(docker network inspect "${project}_default" -f '{{.Internal}}' 2>/dev/null || true)" == true ]]; then
    "${app[@]}" down >/dev/null 2>&1 || true
  fi
  export COMMERCE_DEMO_API_MEMORY=640m
  if [[ -z "$COMMERCE_BEDROCK_ACCESS_KEY_ID" || -z "$COMMERCE_BEDROCK_SECRET_ACCESS_KEY" ]]; then
    stage "Bedrock credentials unavailable; rules and full-text fallback remain available"
  fi
}

start_demo() {
  local demo_password="${COMMERCE_DEMO_PASSWORD:-12345}"
  if [[ "$demo_password" != 12345 ]] && ((${#demo_password}<16)); then
    echo 'Use 12345 or a fictional password of at least 16 characters' >&2
    return 2
  fi
  export COMMERCE_DEMO_MODE="${COMMERCE_DEMO_MODE:-llm}"
  case "$COMMERCE_DEMO_MODE" in
    rules|mock-specialists|llm) ;;
    bedrock) configure_bedrock ;;
    *) echo 'Use bedrock, llm, rules, or mock-specialists' >&2; return 2 ;;
  esac

  local model_backend=""
  if [[ "$COMMERCE_DEMO_MODE" == llm ]]; then
    stage "Checking local Ollama and the model"
    export COMMERCE_LLM_MODEL="${COMMERCE_LLM_MODEL:-qwen35-local:2b}"
    if [[ -n "${COMMERCE_OLLAMA_MODEL_DIR:-}" ]]; then
      if [[ ! -d "$COMMERCE_OLLAMA_MODEL_DIR" ]]; then
        echo 'COMMERCE_OLLAMA_MODEL_DIR must point to an existing Ollama model directory.' >&2
        return 2
      fi
      model_backend=container
    elif [[ "$(uname -s)" == Linux ]] && command -v ollama >/dev/null &&
         curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
      if ! OLLAMA_HOST=127.0.0.1:11434 ollama show "$COMMERCE_LLM_MODEL" >/dev/null 2>&1; then
        echo "Ollama does not have $COMMERCE_LLM_MODEL. Check ollama list and set COMMERCE_LLM_MODEL to an installed text model." >&2
        return 2
      fi
      model_backend=host
    else
      echo 'Start local Ollama and try again, or set COMMERCE_OLLAMA_MODEL_DIR for Docker Ollama. See docs/development.md.' >&2
      return 2
    fi
  fi

  stage "Building the application"
  "${app[@]}" build --pull=false init frontend
  stage "Starting PostgreSQL and waiting for readiness"
  "${app[@]}" up -d --wait --wait-timeout 60 database
  stage "PostgreSQL ready"
  if [[ "$model_backend" == host ]]; then
    stage "Starting the Ollama relay"
    read -r COMMERCE_OLLAMA_BRIDGE_ADDRESS COMMERCE_OLLAMA_BRIDGE_SUBNET < <(
      docker network inspect "${project}_default" --format '{{range .IPAM.Config}}{{.Gateway}} {{.Subnet}}{{end}}'
    )
    export COMMERCE_OLLAMA_BRIDGE_ADDRESS COMMERCE_OLLAMA_BRIDGE_SUBNET
    export COMMERCE_OLLAMA_URL=http://ollama-host:11435
    app+=(--profile host-llm)
    "${app[@]}" up -d --wait --wait-timeout 60 ollama-host
  elif [[ "$model_backend" == container ]]; then
    stage "Starting the demo Ollama server"
    export COMMERCE_OLLAMA_URL=http://ollama:11434
    app+=(--profile llm)
    "${app[@]}" up -d --wait --wait-timeout 60 ollama
  fi
  if [[ -n "$model_backend" ]]; then
    stage "Loading $COMMERCE_LLM_MODEL and waiting for Ollama"
    warm_model
    stage "Ollama model ready"
  elif [[ "$COMMERCE_DEMO_MODE" == bedrock ]]; then
    stage "Bedrock selected in Stockholm with a shared USD 1 daily cap"
  else
    stage "Ollama skipped ($COMMERCE_DEMO_MODE mode)"
  fi
  stage "Preparing the database and starting the API"
  "${app[@]}" up -d --no-build --wait --wait-timeout 100 api
  if [[ "$COMMERCE_DEMO_MODE" == bedrock && -n ${COMMERCE_POLICY_RERANKER_DIR:-} ]]; then
    stage "Preparing the shared fictional policy index"
    if ! "${app[@]}" exec -T api python -B -m decisionops.store.public_policy; then
      stage "Titan index unavailable; policy search will use full text"
    fi
  fi
  printf '    API ready · Customer assistant and Staff assistant available (%s)\n' "$COMMERCE_DEMO_MODE"
  start_service worker "Job worker" 60 --no-deps
  start_service staff-investigator "Investigation worker" 60 --no-deps
  start_service agent-mcp "Agent MCP server" 60 --no-deps
  start_service webhook-worker "Webhook worker" 60 --no-deps
  if [[ "$COMMERCE_DEMO_MODE" == rules ]]; then
    printf '    Coordinator will use the rules workflow when staff investigate a case.\n'
  else
    printf '    Coordinator, Order specialist and Shipment specialist run when staff investigate a case.\n'
  fi
  stage "Starting the web application and waiting for readiness"
  "${app[@]}" up -d --no-build --no-deps --wait --wait-timeout 60 frontend
  health
  stage "DecisionOps ready"
  printf 'Customer  %s/customer\nStaff     %s/copilot\n' "$origin" "$origin"
  printf 'Agents    http://127.0.0.1:%s/mcp  (a manager issues a key: docs/integration.md#try-the-agent-story-from-an-mcp-client-claude-code-or-claude-desktop)\n' "${COMMERCE_DEMO_MCP_PORT:-8766}"
}

stop_demo() {
  local relay model="" remaining
  stage "Stopping the web application, agents, database and Ollama services"
  relay=$("${app[@]}" --profile host-llm ps -q ollama-host)
  if [[ -n "$relay" ]]; then
    model=$(docker exec "$relay" printenv COMMERCE_LLM_MODEL 2>/dev/null) || model=""
  fi
  "${app[@]}" --profile llm --profile host-llm down "$@"
  if [[ -n "$model" ]]; then
    remaining=$(docker ps -q --filter label=com.docker.compose.service=ollama-host)
    if [[ -n "$remaining" ]]; then
      stage "Another Ollama relay is running; leaving the shared model loaded"
    else
      stage "Unloading $model from host Ollama"
      if ! OLLAMA_HOST=127.0.0.1:11434 ollama stop "$model"; then
        printf 'Could not unload %s from host Ollama.\n' "$model" >&2
        return 1
      fi
    fi
  fi
  stage "DecisionOps stopped; demo web port released"
}

case "$command_name" in
  start) start_demo ;;
  scenarios) export COMMERCE_DEMO_RECORDING=1; start_demo ;;
  build) "${app[@]}" build --pull=false init frontend ;;
  health) health ;;
  db) "${app[@]}" exec database psql -U database -d database ;;
  stop) stop_demo ;;
  reset)
    if [[ "${COMMERCE_DEMO_RESET:-}" != "$project" ]]; then
      echo "Set COMMERCE_DEMO_RESET=$project to delete only that fictional database." >&2
      exit 2
    fi
    stop_demo
    if docker volume inspect "${project}_database_data" >/dev/null 2>&1; then
      export COMMERCE_DEMO_RECORDING=1
      # Reseed with the current code: an older built image would migrate and seed an older schema.
      "${app[@]}" build --pull=false init
      "${app[@]}" up -d --wait --wait-timeout 60 database
      if ! "${app[@]}" run --rm --no-deps init sh -ec \
        'alembic upgrade head && python -B -m decisionops.store.demo_data'; then
        "${app[@]}" stop database
        exit 1
      fi
      "${app[@]}" stop database
      "${app[@]}" down >/dev/null 2>&1 || true
    fi ;;
  *) echo 'Usage: bash scripts/demo.sh [scenarios|reset|stop|db|health]' >&2; exit 2 ;;
esac

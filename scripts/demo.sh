#!/usr/bin/env bash
# One entry point for the local shop. Credentials and model calls stay local.
set -euo pipefail
cd "$(dirname "$0")/.."

command_name="${1:-start}"
project="${COMMERCE_DEMO_PROJECT:-decisionops}"
export COMMERCE_DEMO_PORT="${COMMERCE_DEMO_PORT:-8133}"
export COMMERCE_DEMO_ORIGIN="http://127.0.0.1:$COMMERCE_DEMO_PORT,http://localhost:$COMMERCE_DEMO_PORT"
app=(docker compose --env-file /dev/null -p "$project" -f compose.yaml)
origin="http://127.0.0.1:$COMMERCE_DEMO_PORT"

health() {
  curl --noproxy '*' --fail --silent --show-error --retry 5 --retry-delay 1 --max-time 5 "$origin/health"
  echo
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
    *) echo 'Use llm, rules, or mock-specialists' >&2; return 2 ;;
  esac

  local model_backend=""
  if [[ "$COMMERCE_DEMO_MODE" == llm ]]; then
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
      echo 'Start local Ollama and try again, or set COMMERCE_OLLAMA_MODEL_DIR for Docker Ollama. See docs/LOCAL_MODEL.md.' >&2
      return 2
    fi
  fi

  "${app[@]}" build --pull=false init frontend
  if [[ "$model_backend" == host ]]; then
    "${app[@]}" up -d --wait --wait-timeout 60 database
    read -r COMMERCE_OLLAMA_BRIDGE_ADDRESS COMMERCE_OLLAMA_BRIDGE_SUBNET < <(
      docker network inspect "${project}_default" --format '{{range .IPAM.Config}}{{.Gateway}} {{.Subnet}}{{end}}'
    )
    export COMMERCE_OLLAMA_BRIDGE_ADDRESS COMMERCE_OLLAMA_BRIDGE_SUBNET
    export COMMERCE_OLLAMA_URL=http://ollama-host:11435
    app+=(--profile host-llm)
    "${app[@]}" up -d --wait --wait-timeout 60 ollama-host
  elif [[ "$model_backend" == container ]]; then
    export COMMERCE_OLLAMA_URL=http://ollama:11434
    app+=(--profile llm)
    "${app[@]}" up -d --wait --wait-timeout 60 ollama
    "${app[@]}" exec -T ollama ollama show "$COMMERCE_LLM_MODEL" >/dev/null
  fi
  "${app[@]}" up -d --no-build --wait --wait-timeout 100
  health
  printf 'Customer  %s/customer\nStaff     %s/staff\n' "$origin" "$origin"
}

case "$command_name" in
  start) start_demo ;;
  build) "${app[@]}" build --pull=false init frontend ;;
  health) health ;;
  db) "${app[@]}" exec database psql -U database -d database ;;
  stop) "${app[@]}" --profile llm --profile host-llm down ;;
  reset)
    if [[ "${COMMERCE_DEMO_RESET:-}" != "$project" ]]; then
      echo "Set COMMERCE_DEMO_RESET=$project to delete only that fictional database." >&2
      exit 2
    fi
    "${app[@]}" --profile llm --profile host-llm down -v ;;
  *) echo 'Usage: bash scripts/demo.sh [stop|db|health]' >&2; exit 2 ;;
esac

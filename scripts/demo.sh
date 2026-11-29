#!/usr/bin/env bash
# Supported local fictional demo. No provider credentials are forwarded.
set -euo pipefail
cd "$(dirname "$0")/.."
demo_password="${COMMERCE_DEMO_PASSWORD:-12345}"
if [[ "$demo_password" != 12345 ]] && ((${#demo_password}<16)); then
  echo 'Use 12345 or a fictional password of at least 16 characters' >&2
  exit 2
fi
export COMMERCE_DEMO_MODE="${COMMERCE_DEMO_MODE:-rules}"
case "$COMMERCE_DEMO_MODE" in
  rules|mock-specialists|llm) ;;
  *) echo 'Use rules, mock-specialists, or llm' >&2; exit 2 ;;
esac
export COMMERCE_DEMO_PORT="${COMMERCE_DEMO_PORT:-8133}"
export COMMERCE_DEMO_ORIGIN="http://127.0.0.1:$COMMERCE_DEMO_PORT,http://localhost:$COMMERCE_DEMO_PORT"
app=(docker compose --env-file /dev/null -p decisionops -f compose.yaml)
case "${1:-}" in
  build) "${app[@]}" build --pull=false init frontend ;;
  start)
    if [[ "$COMMERCE_DEMO_MODE" == llm ]]; then
      : "${COMMERCE_LLM_MODEL:?Set COMMERCE_LLM_MODEL to an installed local Ollama model}"
      : "${COMMERCE_OLLAMA_MODEL_DIR:?Set COMMERCE_OLLAMA_MODEL_DIR to the existing Ollama models directory}"
      [[ -d "$COMMERCE_OLLAMA_MODEL_DIR" ]] || { echo 'Ollama models directory does not exist' >&2; exit 2; }
      app+=(--profile llm)
      "${app[@]}" up -d --wait --wait-timeout 60 ollama
      "${app[@]}" exec -T ollama ollama show "$COMMERCE_LLM_MODEL" >/dev/null
    fi
    "${app[@]}" up -d --no-build --wait --wait-timeout 100
    ;;
  health) curl --noproxy '*' --fail --silent --max-time 5 "http://127.0.0.1:$COMMERCE_DEMO_PORT/health"; echo; "${app[@]}" ps --all ;;
  db) "${app[@]}" exec database psql -U database -d database ;;
  stop) "${app[@]}" --profile llm down ;;
  reset)
    if [[ "${COMMERCE_DEMO_RESET:-}" != decisionops ]]; then echo 'Set COMMERCE_DEMO_RESET=decisionops to delete ONLY this fictional database' >&2; exit 2; fi
    "${app[@]}" --profile llm down -v ;;
  *) echo 'Usage: bash scripts/demo.sh build|start|health|db|stop|reset' >&2; exit 2 ;;
esac

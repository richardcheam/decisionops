#!/usr/bin/env bash
# Rehearsal hook: measure memory of the whole production stack under the live site's workload.
#   DECISIONOPS_PUBLIC_REHEARSAL_HOOK=$PWD/deploy/production/memory-load.sh bash deploy/production/rehearse.sh --public
# rehearse.sh calls it with the HTTPS URL and the local CA file, after its own public checks, and
# tears the stack down afterwards. Results go to results/scale/m17h-memory (raw samples, phases, run.json).
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
if ! command -v python3 > /dev/null; then
  apt-get update -qq > /dev/null
  apt-get install -y -qq python3-minimal > /dev/null
fi
exec python3 "$root/scripts/memory_load.py" --url "$1" --ca "$2" \
  --project "${DECISIONOPS_COMPOSE_PROJECT:?}" \
  --out "${DECISIONOPS_MEMORY_OUT:-$root/results/scale/m17h-memory}" \
  --model-dir "${DECISIONOPS_MEMORY_MODEL_DIR:-$root/runs/policy-minilm}" \
  --visitors "${DECISIONOPS_MEMORY_VISITORS:-7}"

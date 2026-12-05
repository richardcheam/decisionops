#!/usr/bin/env bash
# Hook driven by deploy/production/rehearse.sh against the production Compose services.
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
url=$1
ca=$2

(
  cd "$root/frontend"
  COMMERCE_PUBLIC_REHEARSAL_URL="$url" ./node_modules/.bin/playwright test \
    --config playwright.customer.config.ts public-demo.spec.ts
)
status=$(curl --fail --silent --noproxy '*' --cacert "$ca" "$url/status.json")
if [[ ${DECISIONOPS_REHEARSAL_DAILY_USD:-0} == 0 ]]; then
  jq -e '.mode == "fallback" and .reason == "spend_limit" and .spend.provider == "unverified" and .spend.daily_used_nanos == 0' <<< "$status"
  echo "Cap exhaustion fell back before any model dispatch."
  python3 "$root/scripts/public_demo_load.py" "$url" "$ca"
else
  jq -e '.mode == "fallback" and .reason == "provider_unavailable" and .spend.provider == "unavailable"' <<< "$status"
  echo "Unavailable Bedrock fell back under the normal cap."
fi

#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
: "${DECISIONOPS_BACKUP_BUCKET:?Set the Lightsail bucket name}"
dump=$(mktemp)
trap 'rm -f -- "$dump"' EXIT

compose=(docker compose --project-directory "$PWD" -f deploy/production/compose.prod.yaml --env-file .env.production)
"${compose[@]}" exec -T database pg_dump -U decisionops -Fc decisionops > "$dump"
"${compose[@]}" exec -T database pg_restore --list < "$dump" >/dev/null

# One key per UTC weekday. The last good copy survives a failed dump or upload.
aws s3api put-object --region eu-west-3 --bucket "$DECISIONOPS_BACKUP_BUCKET" \
  --key "postgres/day-$(date -u +%u).dump" --body "$dump" > /dev/null

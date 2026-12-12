# Integrating DecisionOps (REST intake and webhooks)

DecisionOps plugs into the stack a business already has. This page covers the REST and
webhook side. The MCP side is in [`mcp.md`](mcp.md). Part E of M17 completes this guide with
the shop adapter mapping and the full approval walk-through.

A manager sets this up once, with an approver login:

```bash
export COMMERCE_INTEGRATION_SECRET=<32+ characters>   # on the server, never shared
# 1. a signing key for your helpdesk or carrier
curl -u "$MANAGER_USER:$MANAGER_PASSWORD" -H 'Content-Type: application/json' \
  -d '{"label":"helpdesk"}' https://decisionops.example/api/integrations/keys
# -> {"id":"ik_...","signing_secret":"..."}   (the secret is derived, show it to the integrator)

# 2. where results go, and whether new reports start an investigation by themselves
curl -u "$MANAGER_USER:$MANAGER_PASSWORD" -X PUT -H 'Content-Type: application/json' \
  -d '{"webhook_url":"https://hooks.example.com/decisionops","auto_investigate":false}' \
  https://decisionops.example/api/integrations/settings
```

`auto_investigate` is **off by default**. Only a manager switches it on, with a daily cap
(`auto_daily_cap`, default 10). When it is on, a clear report opens the case and starts the
investigation as `actor = webhook:<key id>`; beyond the cap, or when it is off, the case waits
for a person. No webhook or intake call can approve, confirm, execute or send anything.

## Signing

Every request carries three headers. The signature is an HMAC-SHA256 of
`"<timestamp>." + the raw body`, keyed with the key's signing secret:

```bash
BODY='{"event_id":"helpdesk-1234","order":"FR-10513","text":"My parcel never arrived. Please report it missing."}'
TS=$(date +%s)
SIG=$(printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SIGNING_SECRET" -hex | sed 's/^.* //')
curl -X POST https://decisionops.example/api/v1/intake/messages \
  -H 'Content-Type: application/json' \
  -H "X-DecisionOps-Key: $KEY_ID" -H "X-DecisionOps-Timestamp: $TS" \
  -H "X-DecisionOps-Signature: v1=$SIG" -d "$BODY"
```

A request is refused (401) without a valid signature, with a timestamp more than five minutes
off, or with a revoked key. `event_id` makes a request idempotent: the same id returns the
stored result with `"replayed": true`; the same id with different content is a 409.

## Endpoints (OpenAPI at `/api/v1/docs`)

- `POST /api/v1/intake/messages`: a customer message (`order` or `contact_email`, optional
  `shipment_id`, `text`, up to 3 `photos` of `{url, kind}`). No message is silently
  dropped. The result `status` is one of:
  - `case_opened` / `case_updated`: a clear report of a missing parcel, by the customer site's rules.
  - `needs_triage`: any other delivery claim (`claim_type` is `damaged`, `wrong_item`,
    `missing_item`, `very_late`, `multiple` or `other`, English or French) or anything ambiguous
    tied to the order. It opens or reuses the parcel's case, flagged "Needs triage" for a person,
    and emits `case.needs_triage`. A stated deadline (`deadline`) or urgency (`urgent`) is recorded.
    Damaged, wrong-item and missing-item claims return `photo_suggested: true` when no photo came.
  - `declined`: clearly not a delivery problem (thanks, opening hours, returns, an instruction aimed
    at the system). `reason` is `not_a_delivery_issue` and `topic` says which (`thanks`,
    `opening_hours`, `invoice`, `account`, `product_question`, `returns`, `order_change`,
    `support`, `order_details`, `smalltalk`, `instructions_not_a_claim`), so the helpdesk can show it.
  Only a clear missing-parcel report can start an investigation, and only when a manager enabled that
  for the store. A claim never starts one. Photos
  are untrusted: fetched from https URLs on public addresses only, then re-encoded and stored as
  customer photos. A photo that cannot be fetched is reported and never blocks the case.
- `POST /api/v1/intake/carrier-events`: `{event_id, shipment_id, status, event_at, proof?}` where
  status is `lost`, `in_transit`, `delivered` or `unknown`. It feeds the sweep through the
  idempotent carrier ingest. A delivered event may carry a proof photo URL and a location.

## Webhooks out

Events: `case.opened`, `case.needs_triage`, `proposal.ready`, `case.resolved`, `customer_reply.drafted`. Each is
queued once and delivered as JSON `{id, event, store, occurred_at, data}` with headers
`X-DecisionOps-Event`, `X-DecisionOps-Delivery`, `X-DecisionOps-Timestamp` and
`X-DecisionOps-Signature` (same scheme, keyed with the store's webhook secret, which the manager
sees in `GET /api/integrations/settings`). A non-2xx answer is retried with backoff
(30 s, 2 min, 10 min, 30 min, 1 h, 2 h, 4 h) up to eight attempts. `proposal.ready` carries
`data.approval_link`, a fresh one-time link made at send time; it is dropped if the proposal was
replaced or decided before delivery. Run the sender with
`python -m decisionops.agents.webhook_worker`.

A receiver, in Python:

```python
import hashlib, hmac, time

def valid(secret: str, headers, raw_body: bytes) -> bool:
    stamp = headers["X-DecisionOps-Timestamp"]
    if abs(time.time() - int(stamp)) > 300:
        return False
    expected = "v1=" + hmac.new(secret.encode(), f"{stamp}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(headers["X-DecisionOps-Signature"], expected)
```

## Outbound safety (photo URLs and webhook URLs)

Both use the same guard: https only, no credentials in the URL, a hostname (no IP literals or
`localhost`), every resolved address public (checked after DNS resolution), the connection pinned
to a checked address (so a second DNS answer cannot redirect it), at most three redirects for
photos with each hop checked again, none for webhooks, size and time limits, a declared image
content type for photos, and nothing of ours forwarded (no cookies, no Authorization).

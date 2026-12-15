# Integrating DecisionOps

DecisionOps is a set of delivery-exception agents that plug into the stack a business already
has. There are **three ways in**, and one way back out. The Copilot at `/copilot` is the
reference UI: everything it does is also reachable from the other doors.

| Door | For | What it does | Page section |
|---|---|---|---|
| **MCP client** (Claude Desktop, any MCP host) | an assistant a person already uses | reads cases, drafts, starts an investigation or prepares a batch, hands back an approval link | [MCP clients](#1-mcp-clients) |
| **Signed REST intake** | a helpdesk or a carrier | sends customer messages and carrier events; every message is handled, none is dropped | [Signing](#signing) and [Endpoints](#endpoints-openapi-at-apiv1docs) |
| **Webhooks out** | any system that reacts | `case.opened`, `case.needs_triage`, `proposal.ready` (with an approval link), `case.resolved`, `customer_reply.drafted` | [Webhooks out](#webhooks-out) |
| **Shop and carrier ports** | the platform that holds orders and parcels | DecisionOps reads orders and parcels through two ports and writes only a confirmed, approved proposal | [What a shop adapter must map](#what-a-shop-adapter-must-map) |

```mermaid
flowchart LR
    Assistant[MCP client\nClaude Desktop] -->|Bearer key| Agents[Agent MCP server]
    Helpdesk[Helpdesk] -->|HMAC-signed REST| Intake[/api/v1 intake/]
    Carrier[Carrier events] -->|HMAC-signed REST| Intake
    Agents --> Core[Investigation agents\nevidence, conditions, proposal]
    Intake --> Core
    Core -->|read| Ports[Shop and carrier ports]
    Core -->|webhooks, signed| Receiver[Your receiver]
    Core -->|approval link| Approver[Approver: browser, SSO]
    Approver -->|approve, then confirm| Core
    Core -->|confirmed write, with a verified token| Ports
```

**One rule holds on every door.** Nothing that arrives through a key or a signature can approve,
confirm, execute, escalate or send. A delegated key may *start* an investigation (when a manager
enabled that scope) and *prepare* a batch. A person approves, a person confirms, and approving
creates nothing.

## Setting it up in the Copilot

A manager opens **Integrations** in the Copilot header (staff do not see it, and its routes refuse
them). It issues and revokes agent keys (with the *investigate* scope and a daily cap) and intake keys,
shows each secret once with a Copy button, sets the webhook address and the auto-investigation switch
(off by default), lists the newest webhook deliveries with their state (never their payload), and
shows a ready-to-copy Claude Code command and Claude Desktop config with the key just issued. It is
not available in the public visitor sandboxes: those have no keys. Asking the Copilot "how do agent
keys work?" or "what can you do?" gives a fixed answer written by us (no model), with a link to this
panel for a manager and to the right guide.

## 1. MCP clients

Run the keyed server (`uvicorn decisionops.mcp.agent:create_app --factory`, or the `agent-mcp`
service of the demo stack), have a manager issue a key (`POST /api/agent-keys`, read-only unless
`can_investigate` is set, with a daily cap and a rate limit), and point the client at
`/mcp` with `Authorization: Bearer dok_...`. The tools are `get_attention_summary`, `get_case`,
`explain_conflict`, `draft_customer_reply`, `draft_carrier_claim`, `search_policy`,
`investigate_case` and `prepare_batch`; there is no tool that acts. Text a customer wrote or a
photo showed comes back quoted as `trust: untrusted_customer_text`. Claude Code and Claude Desktop step by step:
[`mcp-clients.md`](mcp-clients.md). Details: [`mcp.md`](mcp.md).

## 2. Helpdesk and carrier

A manager sets the REST side up once, with an approver login:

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


For a local demo only, `COMMERCE_WEBHOOK_LOCAL_RECEIVER=127.0.0.1:<port>` lets webhooks reach one
plain-http receiver on that exact loopback address and port (used by
`scripts/commerce_agent_stories.py`). It does not apply to photos, and the public deployment
refuses to start with it set.

## What a shop adapter must map

DecisionOps never reads a shop's database. It reads through the shop port, and the order tables it
keeps are a snapshot written only from those reads. A real platform needs an adapter that maps the
port contract; the field-by-field list is in [`architecture.md`](architecture.md#plugging-in-another-platform).
In short, `get_order` must return:

- the lines (variant, quantity, price), currency and the guest's `contact_email`;
- the order `status` (`open` or `cancelled`) and the `payment` (status, amount, currency);
- the `shipping_address`;
- `compensations`: every refund and replacement already recorded at the shop, including ones made
  in its back office, each with the shop's own reference (DecisionOps deduplicates by it);
- `supports`: the safety fields the adapter really maps.

**Fail closed.** If an adapter does not map compensations, order status or payment status, the
approval policy never auto-approves for that store, and the Copilot and the approval page say which
check is unavailable. Just before any write, the order is read again through the port and compared
with the snapshot: a cancelled order, a payment or address change, or a new compensation at the
shop makes the proposal stale and returns it to staff with the list of changes. Replacements ship
to the address the shop holds at that moment.

## The approval flow, end to end

1. An investigation (started by staff, a delegated key or an enabled webhook setting) ends in a
   proposal: the exact action, the conditions with their evidence, and a content hash.
2. The proposal is handed over as an **approval link**: `GET` shows a page and approves nothing.
   The link is signed, single use and expires after 15 minutes.
3. An approver signs in (the demo uses Basic login; production would put the page behind your
   SSO/OIDC) and presses **Approve this proposal**. That is a `POST` with JSON, an Origin check and
   the one-time token as CSRF protection. It binds the approval to the exact proposal.
4. **Confirmation is a separate action**: the page's second button, **Confirm and create**
   (`POST /api/approval-links/confirm` with a new one-time token that only the approval returns, the same
   Origin and JSON checks), `POST /api/cases/{id}/execute`, or the button in the Copilot. Only then is the replacement or refund created, after the order is re-read.
5. The result is recorded with its actor: `staff:<user>`, `mcp:<key id>` (starts only),
   `webhook:<key id>` (starts only) or `policy:<version>` (a manager's policy, inside an undo window).

## Try it

```bash
.venv/bin/python -B scripts/commerce_agent_stories.py         # MCP client and webhook stories
```

or follow [`mcp-clients.md`](mcp-clients.md) with a real client.

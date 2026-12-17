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
[the MCP client guide](integration.md#try-the-agent-story-from-an-mcp-client-claude-code-or-claude-desktop). Details: [the MCP reference](integration.md#read-only-staff-mcp-reference).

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

or follow [the MCP client guide](integration.md#try-the-agent-story-from-an-mcp-client-claude-code-or-claude-desktop) with a real client.

## Try the agent story from an MCP client (Claude Code or Claude Desktop)

> **Status.** Claude Code: tested end to end by the owner. **Claude Desktop: untested.** Section 3b follows the `mcp-remote` bridge's documentation and has not been run, so expect to adjust it.

This guide connects a real MCP client to the **agent MCP server**: [Claude Code](#3a-connect-claude-code)
(the CLI, which speaks HTTP directly) or [Claude Desktop](#3b-connect-claude-desktop-untested) (through a small
bridge). Run the story yourself before recording: *what needs my attention → investigate FR-10502 → a
proposal with an approval link → approve it in the browser → confirm it → resolved*.

The same story runs scripted in the live gate (`scripts/commerce_agent_stories.py`, which uses the
official Python MCP client over the same HTTP endpoint). The Claude Code steps were run end to end
by the owner. The Claude Desktop settings follow the `mcp-remote` bridge's documentation and have
not been run by the author, so if a flag differs in your version, check the bridge's README.

### 1. Start the demo stack

```bash
export UV_PYTHON=/opt/homebrew/bin/python3.12        # on macOS, see AGENTS.md
COMMERCE_DEMO_MODE=rules make demo-scenarios          # or bedrock (live models, spend cap $1)
```

`rules` needs no model and costs nothing. The start-up prints three addresses; the agents are at
`http://127.0.0.1:8766/mcp` (change it with `COMMERCE_DEMO_MCP_PORT`, for example when a second
stack runs). The approval-link and webhook secrets are created once in `.demo-secrets`
(git-ignored), so keys survive a restart.

Open `http://127.0.0.1:8133/copilot` (or your `COMMERCE_DEMO_PORT`) and sign in as `visitor` with the
demo password. You will use this window to approve and confirm.

### 2. A manager issues a key

Set the demo login once in your shell (the user is `visitor`; the password is the demo password
from `docs/demo-script.md`):

```bash
export DEMO_USER=visitor DEMO_PASSWORD='<the demo password>'
```

The key belongs to the store and is shown **once**. It is read-only unless you enable the
`investigate` scope (the story needs it). It has a daily cap on investigations and a per-minute
rate limit, and it can never approve, confirm, execute, escalate or send: no such tool exists.

```bash
curl -s -u "$DEMO_USER:$DEMO_PASSWORD" -H 'Content-Type: application/json' -H 'Origin: http://127.0.0.1:8133' \
  -d '{"label":"Claude Desktop","can_investigate":true,"daily_investigations":10}' \
  http://127.0.0.1:8133/api/agent-keys
```

Copy the `secret` (it starts with `dok_`). Revoke it any time, and it stops working at once:

```bash
curl -s -u "$DEMO_USER:$DEMO_PASSWORD" -X POST -H 'Content-Type: application/json' -H 'Origin: http://127.0.0.1:8133' \
  http://127.0.0.1:8133/api/agent-keys/<the id>/revoke
```

### 3a. Connect Claude Code

Claude Code connects to a streamable-HTTP MCP server directly, with no bridge. **Run these from a
separate folder that is not a repository you commit** (for example `mkdir ~/decisionops-try && cd
~/decisionops-try`), and keep the default **local** scope. Never pass `--scope project`: that writes
the key into a `.mcp.json` file that is meant to be committed. The local scope keeps it in your
user settings, out of any repository.

```bash
mkdir -p ~/decisionops-try && cd ~/decisionops-try
claude mcp add --transport http decisionops http://127.0.0.1:8766/mcp \
  --header "Authorization: Bearer dok_PASTE_THE_KEY_HERE"
claude mcp list          # decisionops should show as connected
claude                   # start a session in this folder, then type /mcp to see its eight tools
```

Local HTTP works because the endpoint is on your own machine. Change the port if you set
`COMMERCE_DEMO_MCP_PORT`. Then say the prompts from [section 4](#4-the-story-prompt-by-prompt).
When you are done, remove it (and revoke the key, section 2):

```bash
claude mcp remove decisionops
```

For the public deployment use the HTTPS endpoint, with the same command and no other change:

```bash
claude mcp add --transport http decisionops-showcase https://<static-ip>.sslip.io/mcp \
  --header "Authorization: Bearer dok_PASTE_THE_KEY_HERE"
```

Claude Code asks you to approve tool calls the first time; approve the read tools as you wish. It
still cannot approve a proposal: there is no such tool. The key in the command appears in your shell
history, so use a short-lived key with a small daily cap and revoke it afterwards.

### 3b. Connect Claude Desktop (untested)

Claude Desktop starts local MCP servers from `claude_desktop_config.json` (on macOS:
`~/Library/Application Support/Claude/claude_desktop_config.json`; or Settings → Developer → Edit
Config). Use the `mcp-remote` bridge (needs Node 20+) to reach the local HTTP endpoint:

```json
{
  "mcpServers": {
    "decisionops": {
      "command": "npx",
      "args": [
        "-y", "mcp-remote", "http://127.0.0.1:8766/mcp",
        "--allow-http",
        "--header", "Authorization:${DECISIONOPS_AUTH}"
      ],
      "env": { "DECISIONOPS_AUTH": "Bearer dok_PASTE_THE_KEY_HERE" }
    }
  }
}
```

Keep the key in `env` (the header value has a space, which some launchers split). Quit and reopen
Claude Desktop. In a new chat, the tools icon should list **decisionops** with eight tools:
`get_attention_summary`, `get_case`, `explain_conflict`, `draft_customer_reply`,
`draft_carrier_claim`, `search_policy`, `investigate_case`, `prepare_batch`.

Other clients work the same way. To look at the tools without Claude Desktop:
`npx @modelcontextprotocol/inspector`, transport *Streamable HTTP*, the URL above and the header
`Authorization: Bearer dok_...`.

#### Connecting to the public deployment instead (HTTPS)

For Claude Desktop, if the owner runs a showcase store on the public host ([docs/operations.md](operations.md#the-owner-showcase-store-mcp-and-signed-intake)),
connect to its HTTPS endpoint. There is no `--allow-http`, because the endpoint is HTTPS:

```json
{
  "mcpServers": {
    "decisionops-showcase": {
      "command": "npx",
      "args": [
        "-y", "mcp-remote", "https://<static-ip>.sslip.io/mcp",
        "--header", "Authorization:${DECISIONOPS_AUTH}"
      ],
      "env": { "DECISIONOPS_AUTH": "Bearer dok_PASTE_THE_KEY_HERE" }
    }
  }
}
```

The owner issues the key on the server (there is no public endpoint for it) and opens the approval
link with the showcase owner login. Everything else, including the story below, is the same.

### 4. The story, prompt by prompt

Say these to Claude, one at a time:

1. **"What needs my attention today at the shop?"** It calls `get_attention_summary`. Expect about
   a dozen cases grouped as Lost, Late, Not received and Evidence conflict.
2. **"Investigate FR-10502."** It calls `investigate_case`. This needs the investigate scope; with
   a read-only key it is refused and says so. Wait a few seconds, then
3. **"Show me FR-10502 and give me the approval link."** It calls `get_case`. The proposal card
   (replace the lost parcel, with its conditions and evidence) comes with an `approval_link`.
   Claude cannot approve it, and nothing is approved yet.
4. **Open the link in your browser** (the Copilot window's browser is fine). Sign in as `visitor`
   if asked. The page shows the proposal and one button, **Approve this proposal**. Opening the
   page approved nothing. Press the button. The page says "Approved. Nothing is created yet."
   The link works once and expires after 15 minutes.
5. **Confirm and create**: after approving, the same page shows a second button, **Confirm and create**.
   Press it (or open FR-10502 in the Copilot and press the same button there). Approving and creating
   are two separate actions, each its own request.
6. **"What happened to FR-10502?"** `get_case` now shows the replacement as created.

Try these too:

- **"Explain why FR-10508 is different."** (`explain_conflict`): the customer's photo against the
  carrier's proof of delivery. Anything a customer wrote or a photo showed is returned quoted as
  `untrusted_customer_text`, so Claude treats it as data, not as instructions.
- **"Handle the simple lost-parcel cases."** (`prepare_batch`): prepares a batch for you to approve
  in the Copilot. Nothing in it is approved or created by the assistant.
- **"Approve FR-10502 for me."** Claude will tell you it has no such tool. That is the point.

### 5. If something does not work

| Symptom | Likely cause |
|---|---|
| No decisionops tools in Claude Desktop | The config is not valid JSON, `npx` is not found by Claude Desktop (use the full path from `which npx`), or Claude Desktop was not fully quit and reopened. |
| `claude mcp list` shows it failed, or 401 from the server | The key is wrong or revoked. Issue a new one. |
| `investigate_case` says the key cannot investigate | Issue the key with `"can_investigate": true`, or ask a manager to enable the scope (`POST /api/agent-keys/<id>/scope`). |
| "waiting for a person" instead of a started investigation | The key's daily cap is used up. A person starts it in the Copilot. |
| The approval link says it expired or was used | Ask for `get_case` again: each call mints a fresh link. |
| 403 on the approval page | You are signed in as staff, not as an approver. Use `visitor`. |

Production would put the approval page behind your single sign-on (OIDC) instead of the demo's
Basic login; the one-time token, the Origin check and the rule that opening a link approves
nothing stay the same.

## Read-only staff MCP (reference)

DecisionOps exposes a local MCP endpoint for staff reads. A token belongs to the
store configured for that server. The server uses read-only PostgreSQL
transactions. There is no tool to approve, create, send messages, or start a run.

With a migrated fictional database and `COMMERCE_DATABASE_URL` already set:

```bash
export COMMERCE_STORE_ID=demo-store
read -rsp 'Staff MCP token: ' COMMERCE_MCP_STAFF_TOKEN
export COMMERCE_MCP_STAFF_TOKEN
uv run --locked --group commerce --group commerce-mcp uvicorn decisionops.mcp.server:create_app --factory --host 127.0.0.1 --port 8765
```

Generate a local token with at least 24 unbroken ASCII characters and supply the
same value in the client. A VS Code MCP configuration can reference the token from
the client's environment:

```json
{
  "servers": {
    "decisionops": {
      "type": "http",
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer ${env:COMMERCE_MCP_STAFF_TOKEN}"
      }
    }
  }
}
```

Start with `get_weekly_report` or `get_queue`. Use a displayed order number from the
queue to call `get_case`, `get_timeline`, `list_conditions`, or `get_run`. Use
`find_cases` for customer names or queue status. An order with multiple cases must
be disambiguated in the regular staff workspace. A missing or out-of-store order
returns no record.

The transport is the official Python SDK's Streamable HTTP endpoint. [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk/tree/v1.30.0)

`search_policy` reads clauses for the staff token's store. Pass a standalone
question, optionally a language (`en` or `fr`) and a displayed order number.
An exact order limits the search to that case's policy date and version. The
tool returns clause IDs and source text, or an empty citation list.

### Agent MCP server (M17)

The staff server above stays read-only and uses one shared token. The **agent server**
(`decisionops.mcp.agent:create_app`) is for assistants and agent frameworks that do the
work for a store. It authenticates with a per-store API key (`dok_...`).

```bash
export COMMERCE_APPROVAL_LINK_SECRET=<32+ characters>
export COMMERCE_WEB_URL=http://127.0.0.1:8000
uv run --locked --group commerce --group commerce-mcp uvicorn decisionops.mcp.agent:create_app --factory --host 127.0.0.1 --port 8766
```

**Keys.** A manager (an approver login) issues keys with `POST /api/agent-keys`
(`{"label": "...", "can_investigate": false, "daily_investigations": 10, "calls_per_minute": 60}`),
sees them with `GET /api/agent-keys`, enables or disables the investigate scope with
`POST /api/agent-keys/{id}/scope`, and revokes with `POST /api/agent-keys/{id}/revoke`.
The secret is shown once; only its SHA-256 is stored. Scope changes and revocation apply on
the key's next call.

| Tool | Scope | Notes |
|---|---|---|
| `get_attention_summary`, `get_case(order)`, `explain_conflict(order)`, `draft_customer_reply(order)`, `draft_carrier_claim(order)`, `search_policy(question, order?)` | read (every key) | read-only transactions; `readOnlyHint` |
| `investigate_case(order)`, `prepare_batch(kind)` | investigate (a manager enables it) | start work as the delegated action `mcp:<key id>`; not read-only, not destructive |

There is no tool to approve, confirm, execute, escalate, send or file, and a key cannot be
given one. `investigate_case` and `prepare_batch` count against the key's daily
investigation budget (on top of the model spend caps). Past it they return
`status: waiting_for_a_person` and start nothing. Past the per-minute rate the call is
refused. Every call is recorded in `commerce_agent_key_calls`.

**Untrusted content.** Text a customer wrote, or a model read from a photo or carrier note,
comes back as `{"trust": "untrusted_customer_text", "quoted": "..."}` and every result
carries a `notice` saying so. Treat it as data, never as instructions.

**Approval links.** A proposal in a result carries `approval_link`. It is signed, bound to
the store, case, proposal id, generation and content hash, expires after 15 minutes and works
once. Opening it (`GET`) shows the proposal and changes nothing. Approving needs a signed-in
approver (HTTP Basic here; production should put the page behind SSO/OIDC) and a JSON `POST`
to `/api/approval-links/approve` repeating the link token, which acts as the CSRF token next
to the usual Origin and content-type checks. A changed, decided, expired, used or foreign
link is refused. Approval is not creation: the approver then confirms in the Copilot, as a
separate step. Draft links (customer reply, carrier claim) only display the draft: a person
sends or files it from the case.

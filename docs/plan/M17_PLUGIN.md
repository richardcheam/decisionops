# M17 · Plug-in mode: DecisionOps as agents any e-commerce stack can use

Read this whole file, plus `AGENTS.md`, `docs/architecture.md` (ports, tokens,
MCP servers) and the end of `docs/plan/PROGRESS.md`.

## Product position (this changes how everything is framed)

DecisionOps is **not** an app a business must adopt. It is a set of
**delivery-exception agents that plug into the stack a business already has**:
their shop platform, their helpdesk, their AI assistant. The Copilot UI is a
**reference front end** used for the demo and for businesses with nothing
suitable. The product is the agents, their safety model and their evidence.

Three ways in, one backend:

1. **MCP (agent tools):** any MCP-capable assistant or agent framework calls
   DecisionOps to do the work (investigate, explain, prepare, draft).
2. **REST API + webhooks:** a helpdesk, back office or carrier sends events in;
   DecisionOps sends results and status changes out.
3. **Reference UI:** the existing Copilot and customer site.

## Invariants (unchanged, see AGENTS.md)

- Models choose; they never act. **No interface, MCP or REST, exposes approve,
  confirm or execute to a caller that could be a model.**
- Approval happens only through a human-authenticated action, or the approval
  policy with its brakes. Writes to the shop use the existing signed write tokens.
- The business's shop stays the source of truth; DecisionOps stores its own
  state (cases, evidence snapshots, proposals, approvals, audit, policy, ledger).

## Part A · Agent-level MCP tools

Extend the existing DecisionOps MCP server (M10) with agent tools, reusing the
Copilot tool functions (`decisionops/chat/copilot.py`) and the hybrid router's
validation, never duplicating logic:

- `get_attention_summary`, `investigate_case(order)` (starts the investigation,
  returns a run id), `get_case(order)` (status, conditions, evidence by source,
  proposal), `explain_conflict(order)`, `prepare_batch(kind)`,
  `draft_customer_reply(order)`, `draft_carrier_claim(order)`,
  `search_policy(question)` (with clause citation).
- Tool annotations: read-only where true; `investigate_case` and `prepare_batch`
  are non-destructive but not read-only. No approve/confirm/execute/send tool.
- Every proposal or draft returned includes an **approval link**.

**Approval links:**
- Signed, bound to store, proposal id and content hash (or draft hash), short
  expiry, single use.
- Opening the link never approves anything (GET is safe). It shows a minimal
  approval page; approving requires a logged-in approver session and a POST with
  CSRF protection, then the existing separate confirmation step.
- A changed or stale proposal invalidates the link.
- Tests: link without session, expired, reused, other store, changed proposal,
  GET-only, and an MCP caller trying every tool name to approve: all refused.

Auth: per-store API keys for MCP (hashed at rest, scoped, revocable), separate
from the existing read-only tokens. Rate limits per key.

## Part B · Intake and outbound events (REST + webhooks)

- `POST /api/v1/intake/messages`: a customer message from a helpdesk, email
  gateway or website chat (store, order reference or contact email, text,
  optional photo URLs). Opens or updates a case exactly like the customer site.
- `POST /api/v1/intake/carrier-events`: carrier tracking events (lost, delayed,
  delivered with proof). Feeds the sweep.
- Signed with HMAC per store, timestamped, idempotent (event id), validated
  schemas, rejected without a valid signature. Untrusted text and photos follow
  the M16 rules.
- Outbound webhooks (configurable URL per store, HMAC-signed, retried with
  backoff): `case.opened`, `proposal.ready` (with approval link),
  `case.resolved`, `customer_reply.drafted`.
- OpenAPI docs for the v1 endpoints.

## Part C · Finish the ports

Investigation reads and the execution worker go through the shop and carrier
ports (MCP transport or in-process adapter), so DecisionOps no longer needs the
shop's data in its own tables. Keep evidence snapshots (bound to the proposal
hash) in DecisionOps for audit. The fictional store's data moves behind the
`maison-paris-shop` adapter. Update `docs/architecture.md`.

## Part D · Prove it from another host

1. **MCP client demo:** connect an MCP client (for example Claude Desktop, or
   a small scripted client) to DecisionOps and run the story: "what needs my
   attention" → "investigate FR-10501" → proposal with approval link → approve
   in the browser as an approver → confirm → case resolved. Locally first; on
   the deployed HTTPS endpoint later.
2. **Webhook demo:** a script plays a helpdesk sending "my parcel never
   arrived" for an order; DecisionOps opens and investigates the case and emits
   `proposal.ready` to a local webhook receiver that prints it.
3. Both run in the live story gate (Bedrock, spend cap $1).

## Part E · Integration guide and positioning

- `docs/integration.md`: the three ways in, with copy-paste examples:
  MCP client config, a curl intake call with HMAC signing, a webhook receiver,
  what a shop adapter must map (from the ports contract), and the approval flow.
- README rewritten around the position above: one diagram of the three ways
  in, then the agents, safety model, evaluation. The Copilot is presented as
  the reference UI.
- `docs/demo-guide.md` and `docs/demo-script.md` follow the new video order:
  problem → agents in the reference UI (short) → same agents from an MCP
  client → webhook intake → under the hood → close.

## Done when

- Parts A–E pass their tests; the MCP client story and the webhook story pass
  in the live gate; full serial suite, lint, CI on main green.
- Tag `v1.1-rc1` with a what's-new note.

## Working rules

- One PR per part (A, B, C, D, E), CI green on main after each merge.
- At most two follow-up rounds on any single problem.
- Never create or change AWS resources.
- Report after each part in the AGENTS.md format.

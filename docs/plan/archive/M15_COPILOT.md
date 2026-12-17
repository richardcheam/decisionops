# M15 · Ops Copilot: a chat-first front end, platforms through MCP

Read this whole file before starting. Mockup: `docs/design/copilot-mockup.html`
(open it in a browser). Operating rules: `AGENTS.md`. Current state:
`docs/plan/PROGRESS.md`, `README.md`, `docs/architecture.md`, `docs/demo-guide.md`.

## Why this milestone exists

DecisionOps is complete as a system (M0–M14, tag `v1.0-rc2`): a LangGraph
multi-agent investigation, deterministic eligibility gates, exact-proposal
approval with a separate confirmation, an approval policy with Off/Shadow/On
and an undo window, a scheduled sweep, evidence reading (OCR, vision),
policy retrieval with citations, a spend ledger, Bedrock models, Langfuse
tracing, a read-only MCP server and a full evaluation suite.

The owner tried to rehearse the demo and found the front end is the problem:
the staff workspace shows every feature at once (queues, tabs, menus, dialogs,
dashboards). The story is hard to follow, a three-minute demo is impossible,
and there are many visual bugs (overlapping buttons in the account menu hid
**Approval policy**, missing spacing between buttons, an unstyled policy panel,
amounts entered in cents, a CSP error on an embedded font). Browser tests did
not catch them because they click elements by accessible name.

The fix is a new, much smaller front end: **one chat with the operations
agent**, where results appear as cards and the person approves inside the chat.
The backend stays. This is mostly new UI plus a thin platform adapter layer.

## The product in one sentence

A person delegates delivery-exception work to an agent in a chat; the agent
investigates with tools and proposes; nothing changes in any system until the
person (or the approval policy they enabled) approves the exact proposal and
confirms it.

## Invariants (unchanged, see AGENTS.md)

- Models choose; they never act. The chat agent calls tools; every write goes
  through the existing exact-proposal approval and separate confirmation (or
  the approval policy under `policy:<version>` with its undo window).
- The approve/confirm buttons are UI controls that call the existing endpoints
  directly. The model can never press them, and no prompt can trigger a write.
- No computer use / browser automation by the model. The agent uses tools and
  the UI renders their results.
- Keep everything fictional. Tests never call paid APIs. No AWS changes.

## Part A · The Copilot screen (`/copilot`, becomes the staff home)

Follow the mockup: Apple-like, white, minimal, generous spacing.

1. **Layout:** a header (brand, store pill, approval-policy mode badge,
   "Customer view ↗", "Trace ↗"); a centred chat column (max ~780 px); a right
   panel **Agent activity** showing the current run live: each step (agent or
   rule), the model used, duration and cost, then the total; a composer with
   suggestion chips. Responsive: the panel stacks below on narrow screens.
2. **The agent:** reuse the staff assistant (`decisionops/chat/staff.py`,
   `assistant.py`, `staff_reads.py`) and its read-only tools; add the tools the
   story needs by calling existing domain code, never duplicating logic:
   - `get_attention_summary` (open exceptions grouped by type, which came from
     the sweep before customer contact, oldest case);
   - `investigate_case` (starts the existing investigation graph; streams its
     steps to the activity panel);
   - `get_case_evidence`, `search_policy` (with clause citation);
   - `prepare_batch` (existing batch preparation; reports what the approval
     policy would do in Shadow or does in On, and what needs the person);
   - `explain_conflict` (existing conflict playbook and evidence findings);
   - `draft_customer_reply`, `draft_carrier_claim` (drafts only).
   Tool results are typed and rendered as cards, never as raw JSON or long text.
3. **Cards:** attention summary, investigation steps, evidence (facts plus a
   policy citation block), proposal (Approve this exact proposal → Confirm and
   create, with "Nothing is created until you confirm"), batch (would resolve /
   needs you, agreement so far, Review one by one / Turn policy On), conflict
   (each source and its labelled findings, what the person must verify),
   draft (message or claim with Send/File buttons that use existing endpoints).
4. **Approval policy:** opened from the header badge as one clean panel:
   a segmented control Off / Shadow / On with one line each, actions as a
   checklist, the limit in **euros**, the undo window in minutes, Save visible.
5. **Streaming:** reuse `decisionops/chat/stream.py` and `frontend/src/chat-stream.ts`.
   Show a typing/working state while tools run. Errors become a short card with
   a retry button, never a stack trace.
6. **Customer side:** keep the existing customer site, but simplify it to what
   the story needs (orders, report a problem, case updates). Fix only bugs.
7. **The old staff workspace** (`frontend/src/staff/*`): freeze it at
   `/staff/classic`. No new work there. Remove it from navigation.
8. **Demo story** (must run in about 3 minutes with live models):
   "What needs my attention today?" → "Investigate FR-10501" → approve and
   confirm → "Handle the simple lost-parcel cases" → "Why is FR-10508
   different?" → "Reply to the customers and file the carrier claim".
   Update `docs/demo-guide.md` and `docs/demo-script.md` to this story and
   seed it with `make demo-scenarios`.

## Part B · Platforms through MCP (after Part A works)

Goal: the agent is platform-agnostic. Shop and carrier data come in through
MCP servers, so swapping the fictional store for a real platform is a
configuration change.

1. Define two small ports: **shop** (orders, items, customers, stock, create
   replacement, create refund, send message) and **carrier** (tracking events,
   file claim). Implement them as MCP servers over the existing fictional data:
   `maison-paris-shop` and `demo-carrier`.
2. The agent's tools read through an MCP client (for example
   `langchain-mcp-adapters`), configured in `config/` (server URLs, tokens).
3. **Write tools over MCP stay gated:** a shop write tool only executes when it
   receives a server-verified token for an approved, confirmed exact proposal
   (reuse the proposal hash and generation). Test that a direct call without
   a valid token is refused.
4. Document in `docs/architecture.md` how to plug in another platform (for
   example a Shopify or WooCommerce MCP server) and what the adapter must map.
   Do not integrate a real platform in this milestone.
5. The existing read-only DecisionOps MCP server (M10) stays as it is.

## Quality gates

- **Visual tests:** Playwright screenshot checks in Chromium at 1440×900 and
  390×844 for every card type and the policy panel; a check that no two
  interactive elements overlap and every button has visible spacing. These
  must fail on the old overlapping-menu bug.
- Fix the CSP font error (allow the font or ship it as a file).
- Unit tests for every new tool, the token check on MCP writes, and that no
  model output can trigger approve/confirm.
- Lint, the full serial suite, `make demo` (local model) and
  `COMMERCE_DEMO_MODE=bedrock make demo-scenarios` all pass. Run the whole demo
  story once in bedrock mode (spend cap $1) and record its cost.

## Done when

- `/copilot` runs the full demo story end to end, in Chromium, with no visual
  bugs found by the screenshot checks; Part B works with the fictional MCP
  servers and the gated writes are tested.
- README updated: a short "How it works" with the chat-first design and the
  MCP platform layer; the old workspace mentioned as classic.
- Merged, pushed, tagged `v1.0-rc3`, with a short what's-new note.

## Working rules for this milestone

- Work on branch `roadmap/m15-copilot`. Part A first; commit and push after
  each working step; update `docs/plan/PROGRESS.md` with one line per step.
- At most two follow-up rounds on any single problem; then record it and move on.
- Report at the end in the AGENTS.md format (Done / Verified / Decisions /
  Needs human / Next).

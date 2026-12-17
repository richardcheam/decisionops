# Delivery exception workflow

The browser talks to FastAPI. PostgreSQL holds the orders, carrier events, case
history, evidence, approval and replacement records. The API authenticates
customers and staff separately. Every case is attached to one store and parcel.

<!-- workflow-diagram:start -->

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	intake(intake)
	coordinator(coordinator)
	order(order)
	shipment(shipment)
	join(join)
	legacy(legacy)
	review_gate(review_gate)
	creation_gate(creation_gate)
	execute(execute)
	notify(notify)
	customer_intake(customer_intake)
	__end__([<p>__end__</p>]):::last
	__start__ -.-> customer_intake;
	__start__ -.-> intake;
	coordinator -.-> order;
	coordinator -.-> shipment;
	creation_gate -.-> __end__;
	creation_gate -.-> execute;
	execute -.-> __end__;
	execute -.-> notify;
	intake -.-> coordinator;
	intake -.-> legacy;
	join -.-> __end__;
	join -.-> review_gate;
	legacy -.-> __end__;
	legacy -.-> review_gate;
	order --> join;
	review_gate -.-> __end__;
	review_gate -.-> creation_gate;
	shipment --> join;
	customer_intake --> __end__;
	notify --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

<!-- workflow-diagram:end -->

Delivery events enter through `decisionops/store/delivery.py`. `decisionops/chat/customer.py` checks ownership and
files reports. `decisionops/agents/investigation_worker.py` queues evidence checks and
`decisionops/agents/graph.py` plans and dispatches Order and Shipment specialists in parallel. The evidence rules
live in `decisionops/domain/read_tools.py` and `decisionops/agents/evidence.py`. A model can select scoped
reads through these tracks. Python evaluates the eight eligibility conditions.

`decisionops/domain/cases.py` binds approval to a proposal's generation and content hash.
`decisionops/domain/execution.py` rechecks the approved operation, reserves stock and writes one
replacement. The notify node publishes a verified checkpoint outcome. The case page shows the
saved result after reconciliation. Creation
sets an item aside. Shipment requires a later carrier update.

Workers use leases and PostgreSQL checkpoints. An expired lease can be reclaimed,
and the saved replacement and reservation prevent a replay from repeating effects.

The approval and creation gates read the saved review and confirmation job.
The checkpoint keeps the workflow position across processes without storing a
worker lease. The legacy branch projects existing rules jobs and simulated
Decisions runs through the same gates. Regenerate the diagram with
`.venv/bin/python scripts/export_workflow_diagram.py`.

## Inside the investigation

```mermaid
flowchart TD
    Customer[Customer report] --> Case[Scoped delivery case]
    Sweep[Scheduled parcel sweep] --> Case
    Case --> Graph[LangGraph investigation]
    Graph --> Order[Order specialist]
    Graph --> Shipment[Shipment specialist]
    Order --> |Business records and read provenance| Rules[Deterministic eligibility checks]
    Shipment --> |Carrier events and labelled model findings| Rules
    Rules --> |Eligible options| Proposal[Versioned proposal]
    Proposal --> Human[Staff review]
    Proposal --> Policy[Manager-enabled deterministic policy]
    Policy --> |Shadow observation| Audit[Audit and agreement]
    Policy --> |Eligible action with undo window| Approval[Exact approval]
    Human --> |Explicit approval| Approval
    Approval --> Confirm[Separate confirmation and evidence recheck]
    Confirm --> Result[Recorded outcome and customer update]
    Result --> Claim[Staff carrier claim and recovery]
```

[Architecture and code map](architecture.md)

## How it works

- **Chat first.** Staff work in the Ops Copilot at `/copilot`. A model reads the message and
  picks one read-only tool; Python runs it and fills a fixed card from the typed result:
  attention summary, investigation steps, evidence with its policy citation, proposal,
  batch, conflict and drafts. Approve, confirm, send and file are buttons on the existing
  endpoints, so no model output can act. The earlier staff workspace was removed; the Copilot
  is the staff UI.
- **Platforms through MCP.** Shop and carrier data sit behind two small ports served by the
  `maison-paris-shop` and `demo-carrier` MCP servers. Reads go through an MCP client
  configured in `config/platforms.toml`, so a real platform is a configuration change plus
  an adapter ([how to add one](architecture.md)). Write tools refuse any call that
  lacks a server-verified token for an approved, separately confirmed exact proposal.
- **Photos come from the customer and the carrier, never from staff.** A customer attaches up to
  three photos when reporting a problem; the server checks the file type from its first bytes,
  decodes and re-encodes it (no EXIF, GPS or other metadata survives) and stores it per store.
  The carrier's proof of delivery (photo, signature, location) arrives through the carrier port.
  A worker reads each photo and stores labelled model-read findings with a confidence and the
  photo's source; nothing in a photo can approve, create, send or change a decision, and text
  found inside it is shown as a quote. The vision model only transcribes what it sees (for
  example the address on a label); code compares it with the order's address, so a mismatch is
  code-verified and never a model's opinion ([transcription evaluation](evaluation.md#transcription-protocol-current)).
  Damage readings are assistive only: damaged-item and wrong-item cases always go to a person,
  and Pixtral Large is the default vision model (cost and accuracy in that section).
  Staff can only press "Ask the customer for a photo",
  which sends one fixed message.
- **The Copilot reads intent, it does not act on keywords.** A rule router (English and French,
  `decisionops/chat/intent.py`) picks the read tools; an investigation starts only when the
  person's own imperative names a target (an order number, "this case" with a case selected, or
  a group such as the simple lost parcels), so "check the report" starts nothing. A request for
  the assistant to approve, confirm, send or refund, or to ignore its rules, is refused in the
  person's language. Scores on 61 author-written prompts are in
  [the evaluation](evaluation.md#copilot-routing).
- **Traces.** With Langfuse enabled, each Copilot turn and each investigation is one named
  trace root and every model call nests under it. A Copilot conversation is one Langfuse
  session, and a model call outside a turn is not traced rather than exported alone.

## Detect, resolve, recover

The scheduled sweep opens cases for parcel exceptions and sends eligible customers a
fixed notice before they report the problem. Staff or a manager-enabled rule resolve
cases through evidence checks, exact approval and confirmation. Staff can file claims
with the fictional carrier; recoveries are recorded and served by the operations API.

## The Copilot as a supervisor of named specialists (M19-B)

The Copilot is a manager: it calls specialists as tools and always writes the reply itself. A specialist
never takes over the conversation, and none can approve, confirm, create, send or file. Acting stays with
a person or the deterministic approval policy. The set is the one that already existed, named for what it
does (`decisionops/chat/specialists.py`) and labelled by what really did the work.

```mermaid
flowchart LR
  P[Person] -->|message| C[Copilot: supervisor]
  C -->|refusal rules run first, no model| R[Fixed refusal]
  C --> T[Triage - rules]
  C --> I[Investigation agents - AI agent, rules join]
  C --> E[Evidence reader - rules, code comparison]
  C --> L[Policy lookup - retrieval]
  C --> M[Communication - templates]
  C --> V[Recovery - rules]
  T & I & E & L & M & V -->|cards, facts, short instructions| C
  C -->|fact sheet only| W[Reply wording - AI model]
  W --> K{Fact check}
  K -->|every fact in the sheet| O[Reply]
  K -->|anything invented| F[Fixed wording]
  O & F --> P
```

- **Delegation.** The activity panel shows each turn as the Copilot delegating to the specialists it used, with
  one line per specialist (`rules`, `retrieval`, `templates`, `AI agent`, `fixture agents`). A request that spans
  several specialists ("investigate FR-10509 and draft the customer reply") is planned and delegated in one turn.
- **Read-only loop.** After the first plan a model may ask for one more read tool at a time. Code accepts it only
  if the person's own words name that tool and it is a read tool (`LOOP_TOOLS`: never `investigate_case` or
  `prepare_batch`, which only the person's words can start). A turn has a budget (`chat/turn_budget.py`): at most 4
  specialist calls, an estimated model cost of $0.01 including the reply, and 20 seconds. When it runs out the
  Copilot answers with what it found and says what it did not check.
- **Just-in-time instructions.** Each specialist carries its own short, versioned instructions
  (for example "never claim creation without a created proposal"). They reach the reply model next to, not inside,
  the fact sheet, so they can never allow a fact. The turn records which ones were attached (`instructions` on the
  turn, and as the input of the `copilot_reply` trace node).
- **Memory.** Only identifiers: the order numbers the last three turns listed or focused on, so "it", "that order" or
  "the second one" resolve to an order this conversation showed. A fact is never carried between turns: every tool
  reads again, and with nothing to point at the Copilot asks which order.
- **Every reply** still goes through the grounded-reply verifier (M19-A).

### Deployment profiles

`DECISIONOPS_PROFILE` (`aws`, the default, `eu-cloud` or `local`) selects the provider behind every model-using component through one factory,
`decisionops/llm/profiles.py`; `config/model_costs.toml` `[profiles.*]` names the models for each role (`default_small`, `large`, `vision`,
`vision_fallback`). Bedrock goes through `MeteredClient`. The other two share one OpenAI-compatible adapter, `PublicCompatModel`
(`decisionops/llm/public_compat.py`, the chat-completions API through `ChatOpenAI`), whose transport, `MeteredCompatTransport`, applies the same limits:
the host, port and path are pinned to the profile's endpoint (the global `api.mistral.ai` is refused whatever the environment says), the model must be one
of the profile's roles, output is 1 to 512 tokens, no tools or streaming, the worst case is reserved in the shared ledger before the call and settled
from the provider's own usage, throttling is retried twice, and a timeout or an unverified reply keeps its reservation. An unknown profile, an unpriced
model, an unapproved host or a missing key stops the app at startup. A `local` profile has no price table: its calls cost nothing, hold one nanodollar in
the ledger and are still counted and bounded, and it never sends a credential. The Mistral models are priced at list price times 1.1 (regional
inference). With no Titan embeddings, `eu-cloud` and `local` answer policy questions from the lexical stage and the local reranker. The README table says
which component runs where; `scripts/check_provider_models.py` lists the models an endpoint serves.

### The Copilot's model chain

The Copilot's own model is Devstral (`mistral.devstral-2-123b` on Bedrock). If a call to it fails for any reason (unavailable, throttled, refused by
the spend ledger or the turn budget, a reply that does not parse), the same request goes to Nova Micro; if that also fails, the Copilot answers with its
rules router and fixed wording, as it does with no model at all (`decisionops/chat/fallback.py`). Every answer from any model passes the same fact check, a
fallback model is never trusted more than the first, and the activity panel says when Nova Micro answered after Devstral failed. Devstral is an owner choice
(see "Known limitations" under "Copilot model comparison" in `docs/evaluation.md`); the other roles (investigations, the staff assistant) keep their models.

### The photo reader's model chain

Same pattern as the Copilot's chain, in `decisionops/llm/vision_chain.py`. The vision model is Pixtral Large (`selection.vision`). If it cannot
answer (unavailable, throttled, refused by the spend ledger, a reply that does not parse or has the wrong shape), the same image goes to a second
Bedrock vision model, Nova Lite (`selection.vision_fallback`, priced in `config/model_costs.toml` like every model the gateway allows). If both fail,
the photo waits in its retry state and the evidence card says "Reading the photo, retrying (model busy)". A reading by the second model is stored
with that model's id and `fell_back_from`, the card shows "read by Nova Lite, Pixtral could not", and the `Photo reading` trace ends with
`read_by` and `failed_before`. It goes through the same validation and confidence threshold, stays a labelled "model-read" finding, and the
comparison with the order's address stays code. A normal reading carries no extra mark.

## Approval policy, detection and recovery

Managers can leave the policy off, observe it in shadow mode, or enable it. People read these as Manual, Test run
(no actions) and Automatic; "test run" is shadow mode, as in shadow testing. The code, the API and the audit log keep
`off`, `shadow` and `on`, and the words live in `domain/policy_words.py`. Switching on without an override needs a
minimum of reviewed test-run decisions (`COMMERCE_POLICY_MIN_REVIEWED`, default 50) and no unsafe one; a manager
override with a recorded reason stays possible.
Shadow mode records what the current policy would do for each completed check.
The agreement rate uses exact proposals that also received a human review.
When enabled, the worker can approve a low-value, clearly evidenced loss.
It records the policy version, proposal hash and undo deadline. A separate worker
tick confirms the approved action after the deadline and rechecks the proposal
against current evidence. A changed proposal, payment, carrier or stock record
can stop the action. The case returns to staff for review.

**Brakes.** (All four caps are configurable defaults: a manager sets them with the rest of the policy.) While the policy is On, a ledger counts its automatic approvals over a
rolling 24 hours. Before each approval the worker, holding the per-store policy
lock, checks four caps (defaults in `domain/brakes.py`, editable by a manager as
part of the policy): approvals per day (20), their total value (EUR 300), approvals
per customer (1) and staff undoes of automatic approvals (3). A guest is counted by
their normalised contact email. If approving one more case would exceed a cap, that
case is left to a person and the system lowers the policy from On to Shadow as a new
immutable version whose actor is `system:brake:<reason>`. The pause is also a case
event (`policy_paused`) and a notice to the manager who switched the policy On,
shown in **Approval policy**. Approvals still waiting out their undo window are
cancelled by the version change and return to staff. The system only ever lowers
the policy and cannot save settings; only a manager raises it again. A recheck that
replaces an approval does not count twice, and changing a cap does not discard the
Shadow evidence (it only depends on actions, amount limit and undo window).

The investigation worker scans for new parcel problems every 15 minutes. A manager
can also run it now with `POST /api/operations/sweep`. The first scheduled run
leaves existing seeded cases for staff to handle. New cases enter the same
bounded investigation queue. Owners with an order reference receive a fixed
in-app notice when the sweep detects a problem before a customer report.

Staff can review and file a claim with the fictional carrier from a case. The
draft uses the parcel and verified loss or damage evidence. Filing checks the
current draft hash and saves one receipt. The operations totals (`GET /api/operations`) come from saved
cases, completed actions and carrier receipts. No carrier claim in the demo
represents a transfer of real money.

The weekly insights group shipments by Paris dispatch week, carrier and city.
The current dispatch week is still in progress. The previous four weeks provide
a baseline. Small groups can appear in the report without an anomaly flag.
In model mode, the model can summarize the aggregates. The application rejects
unrecognized numbers, dates and order references and uses a summary built from
the saved counts if generation fails.

## Policy retrieval and proposal binding

Deterministic rules decide eligibility from payment, shipping and other saved
business records. A new proposal records the version of the policy row and
the governing clause IDs where a matching clause is documented. The same
proposal hash still binds the requested items and source versions. A previous
approval retains its original hash and is checked against the original
document shape and current evidence versions.

The staff assistant and MCP can search the store's policy documents. The query
filters the store, preferred language and active policy edition before ranking.
A selected case also binds the lookup to the policy version for that order
and the case date. The ordinary demo activates only the edition enforced by
its policy row. The additional editions and stores are indexed in disposable
benchmark databases. The assistant quotes sourced clauses with their IDs. It
keeps the previous policy question for recognised follow-ups. A query with
no admitted clause gets a refusal.

Policy chunks are whole clauses. PostgreSQL stores the text, edition and date
alongside the case database. It can apply those filters in the same query on
either side of hybrid search. GIN supports French and English full-text search.
The pgvector HNSW indexes use half-precision vectors and cosine distance.
The product prefers the frozen Titan V2 and MiniLM selector when the current edition is fully indexed and the model is available. Full-text preserves policy lookup when those prerequisites are unavailable. A verified refusal stays a refusal.

The hybrid mode combines lexical and dense ranks with reciprocal rank fusion.
Contextual headers, multilingual reranking and parent-section context are
independently configurable. The staff rules and approval path do not read
model-generated retrieval results.

This setup avoids operating a second database for a few hundred clauses.
HyDE, GraphRAG, ColBERT and multi-hop search add models or indexing complexity
without an identified requirement from this corpus. The separate scale
benchmark measures whether a dedicated store helps at larger sizes.
[Policy evaluation](evaluation.md#policy-clause-retrieval)

## Choosing a vector engine

DecisionOps keeps pgvector so policy evidence can be versioned and filtered in the case database. A separate search service adds an index to build, synchronize, back up, and monitor.

The benchmark compared the lowest observed p95 latency among approximate settings with at least 95% mean recall@10. Values describe a single-client, local benchmark with balanced metadata filters.

| Vectors | Filter | Fastest qualifying pgvector setting | Fastest qualifying Qdrant setting |
|---:|---|---|---|
| 100,000 | No filter | pgvector float16 ef=40, 1.28 ms | Qdrant float32 ef=100, 2.40 ms |
| 100,000 | 10% region | pgvector float16 ef=100, 2.54 ms | Qdrant float32 ef=40, 2.11 ms |
| 100,000 | 1% store | pgvector float16 ef=40, 9.58 ms | Qdrant float32 ef=40, 2.09 ms |
| 1,000,000 | No filter | pgvector float16 ef=100, 5.76 ms | Qdrant float32 ef=200, 6.64 ms |
| 1,000,000 | 10% region | pgvector float16 ef=200, 10.69 ms | Qdrant float32 ef=40, 2.88 ms |
| 1,000,000 | 1% store | pgvector float16 ef=200, 46.39 ms | Qdrant float32 ef=40, 2.49 ms |

- **No filter.** No Qdrant crossover was observed up to 1,000,000 vectors.
- **10% region.** Qdrant first led at 100,000 vectors, the smallest tested size.
- **1% store.** Qdrant first led at 100,000 vectors, the smallest tested size.

The synthetic filters, SIFT descriptor distribution, and forced PostgreSQL HNSW plans limit transfer to production. Recheck with the production filter distribution and include the PostgreSQL planner's exact filtered path before deciding to operate a second engine.

## Retrieval at scale

Policy retrieval has two stages, and only the first one grows with the corpus.

- **First stage (candidates).** Titan embeds the question, and PostgreSQL returns the nearest clauses in the
  scope of the store, language and edition. This is the part that meets corpus growth. In the M11-scale benchmark
  (`docs/evaluation.md`, "Vector search at scale") an exact scan costs 23.6 ms at the median for 100,000
  vectors and 299.2 ms for 1,000,000, so it grows with the corpus and is only right for small ones. An HNSW
  index keeps it flat: pgvector with float16 storage (`halfvec`) answered the unfiltered query at 5.76 ms p95 at
  1,000,000 vectors with 98.0% recall@10 at ef=100, and stored them in 825 MiB against 1,340 MiB for float32. Selective filters are
  where it strains (1% store filter: 46.4 ms p95 at 1,000,000 vectors against 2.49 ms for Qdrant), which is the
  signal to quantize further, move to a disk-based ANN index, or run a dedicated engine, as "Choosing a vector
  engine" above lays out.
- **Second stage (reranker).** The cross-encoder only reads the top-k candidates (five in the frozen protocol),
  so its cost is a function of k and passage length, not of corpus size: the same five short pairs whether the
  index holds 500 clauses or 5 million. Growing the corpus does not change its memory or latency. Tokens per pair
  are capped at 256 (the longest pair in the frozen sets is 117).
- **In production the reranker is a shared model-serving service**, not a copy in every API process. The public
  stack runs it as one small internal service (`decisionops.llm.rerank_service`): loaded lazily, unloaded after
  an idle period, reachable only on the internal network, and refusing to start on weights that differ from the
  measured release. A larger deployment would put the same call behind a hosted model-serving endpoint
  (a GPU or autoscaled CPU pool shared by every service); the caller only needs `score(query, passages)`, and
  falls back to full-text lookup if the service is unavailable.

## Platforms through MCP

The agent does not depend on one shop or carrier. Shop and carrier data sit
behind two small ports, and each port can be reached through an MCP server:

| Port | Reads | Gated writes |
|---|---|---|
| shop (`maison-paris-shop`) | `get_order(order)`, `get_stock(variants)` | `create_replacement(write_token)`, `create_refund(write_token)`, `send_message(write_token, text)` |
| carrier (`demo-carrier`) | `tracking_events(shipment_id)`, `proof_of_delivery(shipment_id)` (photo, signature, location; read-only) | `file_claim(write_token)` |

`decisionops/platforms/fictional.py` implements both ports over the fictional
Maison Paris data. `decisionops/mcp/platforms.py` serves them as MCP servers
(`python -m decisionops.mcp.platforms shop` or `carrier`, bearer token
`COMMERCE_PLATFORM_MCP_TOKEN`). `config/platforms.toml` chooses, per port,
whether DecisionOps calls the adapter in-process (tests and the local demo)
or the MCP server at a URL. `COMMERCE_PLATFORM_TRANSPORT=mcp` switches both
ports. The Copilot's evidence card reads order, customer, stock and carrier
events through these ports.

**Writes stay gated.** A write tool acts only with a write token. DecisionOps
signs it (HMAC with `COMMERCE_PLATFORM_WRITE_SECRET`, valid for two minutes)
only after its own database shows that the write was authorised:

- create a replacement or refund: an approval of the exact proposal (case,
  generation, proposal id and content hash, operation id), and a separate
  confirmation of that operation. The confirmation is a person's execute
  request, or an approval-policy confirmation whose undo window has ended;
- send a message: an authenticated person sending this exact text;
- file a claim: an authenticated person filing this exact claim draft.

The server checks the signature, kind, store and expiry. It then re-checks
the same facts in the database and calls the existing domain function.
`execute` re-checks the evidence once more and is idempotent per operation.
A call without a valid token is refused. So is a forged, expired or
other-store token, a token whose proposal changed, or a token of the wrong
kind (`tests/test_platforms.py`). No model-facing module can mint a token,
and a test checks that.

The read-only staff MCP server from M10 (`decisionops/mcp/server.py`) is
unchanged. M17 adds a second, keyed **agent MCP server**
(`decisionops/mcp/agent.py`) for assistants: per-store, hashed, revocable API keys; read
tools by default; `investigate_case` and `prepare_batch` only for keys a manager enabled,
under a daily cap, audited as `mcp:<key id>`; results that quote customer text as
untrusted content; and one-time approval links that never approve on opening. It reuses the
Copilot's tool functions, so the logic exists once. See `docs/mcp.md`.

### Plugging in another platform

A Shopify or WooCommerce integration is a new MCP server that offers the same
six tools. Point `url` in `config/platforms.toml` at it. No real platform is
integrated in this milestone. The adapter must map:

- **Orders:** the displayed order number to the platform order. `get_order` returns the facts
  that can cause a double or wrong compensation, and a real platform **must map all of them**:
  - `status` (`open` or `cancelled`);
  - `currency`, the customer display name, `contact_email` (or null) and `lines` as variant id,
    quantity and unit price in minor units;
  - `payment` (`status` of `paid`, `pending` or `failed`, `amount_minor`, `currency`);
  - `shipping_address` (`address`, `city`), the address a replacement ships to;
  - `compensations`: every refund and replacement the shop has recorded for the order, **including
    those made directly in its back office**, each as `{id, kind, created_at, lines}`. The `id` is
    what makes them countable once: for something DecisionOps created, the platform stores the
    DecisionOps operation id as its idempotency reference and returns it as the `id`; for
    something made in the back office it is the shop's own reference.
  - `supports`: the list of safety fields the adapter really maps (`status`, `payment`,
    `shipping_address`, `compensations`). An adapter must not list one it cannot fill.
  A field the adapter does not return is not compared, so the matching change cannot make a
  proposal stale. **DecisionOps therefore fails closed:** if `supports` lacks `compensations`,
  `status` or `payment` (or is missing, or the shop cannot be read), the approval policy never
  auto-approves in that store (`check_unavailable`; manual only, also in Shadow), and the Copilot's
  proposal card, the batch row and the approval page show one line naming the check, for example
  "Not checked for this store: refunds and replacements already made at the shop. The shop
  connection does not report it, so approval needs a person." Staff can still approve by hand.
- **Stock:** available units per variant (on hand minus reserved).
- **Tracking:** carrier events with status, time and whether the event came
  from the carrier (verified), oldest first.
- **Writes:** verify the DecisionOps write token before acting. A remote
  platform cannot read the DecisionOps database. It must therefore call back
  to DecisionOps to confirm the token's binding, or receive the write only
  from DecisionOps' execution step, which re-checks the binding before
  forwarding. Map `create_replacement` to a zero-price replacement order and
  `create_refund` to a refund of the approved amount, both idempotent on the
  operation id. Map `send_message` to the platform's customer messaging, with
  the exact approved text.

### The order tables are a snapshot of the shop (M17-C)

The shop is the source of truth. DecisionOps keeps a synchronised copy of the order (lines,
currency, guest contact email) in its own tables, because a proposal is bound by hash to the
facts it was made from and because the repeat-claimer, brake and policy conditions read them.
`decisionops/platforms/snapshot.py` is the only writer, and it writes only what the shop port
returned (never a model, never staff):

- **Before every execution** `domain.execution.execute` re-reads the order through the shop port
  (`get_order`) and compares it with the snapshot. If a line, a quantity, a price or the currency
  differs, or the order is gone, the snapshot is brought up to date and the proposal is stale: the
  case returns to `needs_review` with an `approval_invalidated` event whose check is
  `order_changed_at_source` and lists what changed. Nothing is created. A person investigates
  again against the corrected facts, so a changed order cannot loop. If the platform cannot be
  reached, nothing executes (`SourceUnavailable`): an action is never taken on an order that could
  not be checked.
- **The worker** runs the same comparison for orders with a waiting or approved proposal, so staff
  see a stale proposal before they confirm it. An unreachable platform stops that pass and changes
  nothing.
- **With the shop on MCP**, the execution worker (`domain/jobs.py`) re-reads the order, mints the
  write token and calls `create_replacement` or `create_refund` on the platform, which verifies
  the token and writes in its own transaction. DecisionOps then only reconciles the committed
  operation. Voucher and wait-and-recheck have no port tool and are recorded by DecisionOps.
  In-process, the adapter is the same `execute` function (`check_source=False`, since the adapter
  is the source), so both paths share one set of checks.
- **The fictional store** is served only through the `maison-paris-shop` and `demo-carrier`
  adapters. In the demo the adapter and the snapshot live in one database, so a read through the
  port returns what the snapshot already holds; the tests put a port double that differs from the
  tables in front of it (`tests/test_snapshot_ports.py`) and run the MCP path end to end.

**What makes a proposal stale (M17-C2).** Each of these, seen in the pre-execution re-read or the
worker pass, returns the case to staff with the change listed in the event
(`order_changed_at_source`): a line, quantity, price or the currency; the order status (a cancelled
order is also not "paid" for compensation, with the reason `order_cancelled`); the payment status or
amount; the shipping address (compared after trimming and case folding; the first address the
snapshot ever records is not a change); and any refund or replacement at the shop that DecisionOps
does not know. Such a compensation is written into `resolutions` once (`shop_ref` = the shop's id,
no operation), so the order-level `no_previous_compensation` and the customer-level repeat-claimer
count include the shop's records as well as DecisionOps's own, deduplicated by the shop's id. A refund
made in the back office after approval therefore blocks a second refund. If the database guard
refuses to record a compensation (it exceeds the ordered quantity), the change is still reported on
every read until a person reconciles it. A replacement is created for the address the shop holds
at execution: the re-read has just refreshed it, and it is stored on the replacement
(`ship_to_address`, `ship_to_city`) and in the `executed` event.

Limits, stated plainly. Order lines that shipments or resolutions still reference cannot be deleted
from the snapshot; the change is still reported and the proposal is stale, but a person reconciles
those rows. Anything outside the contract (a discount, a tax change, a gift note) cannot invalidate
a proposal. The investigation's evidence tools read the snapshot, not the port: each observation
records a source version and a hash, and the approval binds to them. The snapshot is refreshed from
the port by the worker and at execution, not on every read. Deploying this change makes any proposal
that was waiting stale once, because the observed order rows gained fields.

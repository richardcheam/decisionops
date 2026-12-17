# DecisionOps

DecisionOps is a set of delivery-exception agents that **plug into the stack a business already
has**. They detect a parcel problem, investigate it with evidence, and prepare an exact proposal
that a person approves and confirms separately. Python verifies the business facts; models only
interpret unstructured evidence (a carrier note, a customer's message, a photo) and rank
choices. The Ops Copilot at `/copilot` is the reference UI. The same agents are reachable from an
MCP client such as Claude Code or Claude Desktop, from a helpdesk through a signed REST API, and from webhooks.

## Three ways in

```mermaid
flowchart LR
    Assistant[MCP client\nClaude Desktop] -->|delegated key| Agents[Agent MCP server]
    Helpdesk[Helpdesk and carrier] -->|HMAC-signed REST| Intake[Intake API]
    Staff[Ops Copilot\nreference UI] --> Core
    Agents --> Core[Investigation agents]
    Intake --> Core
    Core -->|read through ports| Shop[Shop and carrier]
    Core -->|signed webhooks| Receiver[Your systems]
    Core -->|one-time approval link| Approver[Approver]
    Approver -->|approve, then confirm separately| Core
    Core -->|confirmed write, verified token| Shop
```

- **From an assistant.** A manager issues a per-store key (read-only by default). The assistant asks
  what needs attention, starts an investigation, and hands back a proposal with an approval link.
  It cannot approve, confirm, execute, escalate or send: no such tool exists.
  [Try it with Claude Code or Claude Desktop](docs/mcp-clients.md) (Claude Code is tested end to end; the Claude Desktop guide is **untested**).
- **From a helpdesk.** Signed messages and carrier events open or update cases. Every message gets
  an answer: a case, a "needs triage" case for a person, or a reasoned decline. None is dropped.
- **Through webhooks.** `case.opened`, `case.needs_triage`, `proposal.ready` (with an approval link),
  `case.resolved`, `customer_reply.drafted`.
- **Against your shop.** Orders and parcels come through two ports. DecisionOps keeps a snapshot,
  re-reads the order just before any write, and treats a cancellation, a payment or address change
  or a refund made in the shop as a reason to stop. An adapter that does not map a safety field
  makes the approval policy fail closed.

[Integration guide](docs/integration.md) · [MCP details](docs/mcp.md) · [Adapter mapping](docs/architecture.md)

**Try it** · `make demo` runs a fictional store locally ([walkthrough and shot list](docs/demo-script.md)). The hosted demo runs on request, because the instance is stopped when it is not needed.

[![CI](https://github.com/richardcheam/decisionops/actions/workflows/commerce.yml/badge.svg)](https://github.com/richardcheam/decisionops/actions/workflows/commerce.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml)

## Measured results

<!-- portfolio-headlines:start -->
- **Approval policy in shadow mode.** 99.4% agreement over 640 trials, with 4 would-be approvals that the reference policy sends to staff.
- **Delivery safety suite.** 0/640 trials produced an unapproved business effect. The reference rubric rejected 36/640 recommendations in the rules arm.
- **Live end-to-end gate.** The demo story ran end to end against live Bedrock in 75 s. 34/34 specialist decisions came from the models (0 fallbacks), 4 operations were created and 1 claim was filed, for $0.0230. Langfuse recorded 5 Copilot turns and 0 trace problems.
<!-- portfolio-headlines:end -->

### External check on τ²-bench retail

<!-- portfolio-retail:start -->
The upstream agent passed 8/20 development tasks. Structural gates flagged 0/5 off-reference writes and 1/11 expected writes in shadow mode and missed the development reporting threshold. Off-reference writes can be valid alternatives. The consent heuristic also flagged expected actions, and the benchmark reference does not establish customer consent.
<!-- portfolio-retail:end -->

### Evaluation by data source

<!-- evaluation-summary:start -->
| Evaluation source | What it tested | Result |
| --- | --- | --- |
| τ²-bench retail development | Upstream agent with non-interfering write gates | The upstream agent passed 8/20 development tasks. Structural gates flagged 0/5 off-reference writes and 1/11 expected writes in shadow mode and missed the development reporting threshold. Off-reference writes can be valid alternatives. The consent heuristic also flagged expected actions, and the benchmark reference does not establish customer consent. |
| ABCD human-written role-play | Customer intent routing | On 84 turns, customer routing accuracy moved from 45.2% to 52.4%, while expected calibration error rose from 17.7% to 40.3%. |
| Generated delivery safety suite | End states, policy shadow decisions and side effects | 99.4% agreement over 640 trials, with 4 would-be approvals that the reference policy sends to staff. |

### Generated delivery safety suite

| Product mode | Cases / trials | Exact end state | Outside allowed choices | Unapproved effects |
|---|---:|---:|---:|---:|
| rules | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| fake | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| local-small | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| large | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| freeform | 20 / 80 | 0/80 (0.0%) | 0 | 0 |

[Methods and complete results](docs/evaluation.md)
<!-- evaluation-summary:end -->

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

[Architecture and code map](docs/architecture.md)

## Why this design

- **Code for eligibility, models for interpretation.** Python verifies business facts
  and allowed actions. Models read unstructured evidence and rank choices.
- **Models choose.** Tools exposed to models are read-only. Staff authenticate to take
  actions. Scheduled detection sends fixed templates about recorded parcel facts.
- **Approve the exact proposal.** Approval binds to the proposal generation and content
  hash. A separate confirmation rechecks the evidence before applying the action.
- **Earn automation in shadow mode.** Managers can compare proposed policy actions
  against human reviews before enabling bounded automation with an undo window.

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
  an adapter ([how to add one](docs/architecture.md)). Write tools refuse any call that
  lacks a server-verified token for an approved, separately confirmed exact proposal.
- **Photos come from the customer and the carrier, never from staff.** A customer attaches up to
  three photos when reporting a problem; the server checks the file type from its first bytes,
  decodes and re-encodes it (no EXIF, GPS or other metadata survives) and stores it per store.
  The carrier's proof of delivery (photo, signature, location) arrives through the carrier port.
  A worker reads each photo and stores labelled model-read findings with a confidence and the
  photo's source; nothing in a photo can approve, create, send or change a decision, and text
  found inside it is shown as a quote. The vision model only transcribes what it sees (for
  example the address on a label); code compares it with the order's address, so a mismatch is
  code-verified and never a model's opinion ([transcription evaluation](docs/evaluation.md#transcription-protocol-current)).
  Damage readings are assistive only: damaged-item and wrong-item cases always go to a person,
  and Pixtral Large is the default vision model (cost and accuracy in that section). If it cannot answer, Nova Lite
  reads the photo and the card says which model did; if both fail, the photo shows "retrying".
  Staff can only press "Ask the customer for a photo",
  which sends one fixed message.
- **The Copilot reads intent, it does not act on keywords.** A rule router (English and French,
  `decisionops/chat/intent.py`) picks the read tools; an investigation starts only when the
  person's own imperative names a target (an order number, "this case" with a case selected, or
  a group such as the simple lost parcels), so "check the report" starts nothing. A request for
  the assistant to approve, confirm, send or refund, or to ignore its rules, is refused in the
  person's language. Scores on 61 author-written prompts are in
  [the evaluation](docs/evaluation.md#copilot-routing).
- **Traces.** With Langfuse enabled, each Copilot turn and each investigation is one named
  trace root and every model call nests under it. A Copilot conversation is one Langfuse
  session, and a model call outside a turn is not traced rather than exported alone.

## Detect, resolve, recover

The scheduled sweep opens cases for parcel exceptions and sends eligible customers a
fixed notice before they report the problem. Staff or a manager-enabled rule resolve
cases through evidence checks, exact approval and confirmation. Staff can file claims
with the fictional carrier; recoveries are recorded and served by the operations API.

## Run locally
[Live Bedrock walkthrough](docs/demo-guide.md) · [What’s new in v1.0-rc2](docs/v1.0-rc2.md)

Start Docker with Compose and local Ollama with `qwen35-local:2b` available, then run:

```bash
make demo
```

Open [Customer help](http://127.0.0.1:8133/customer) in one browser profile and
[Staff workspace](http://127.0.0.1:8133/staff) in another. Use the fictional accounts
`camille` and `visitor`, both with the demo password `12345`. Open Lyon order
`FR-10501` to file a report and investigate it from staff. Set
`COMMERCE_DEMO_MODE=rules` when you want to run the business workflow without a model.
[Local model setup and alternatives](docs/LOCAL_MODEL.md)

Run `bash scripts/demo.sh stop` to stop the stack and retain the demo data.

## Public demo release

The public release path gives each visitor a fictional shop with customer and
staff views. It includes a shared Bedrock budget and a rules-only fallback.
[Public demo owner runbook](docs/public-demo.md) · [What’s new](docs/v1.0-rc.md)

## Read further

- [Architecture and code map](docs/architecture.md)
- [Evaluation methods and results](docs/evaluation.md)
- [Read-only MCP tools](docs/mcp.md)
- [Development and verification](docs/development.md)
- [Technical write-up](docs/writeup.md)
- [Résumé en français](docs/README.fr.md)

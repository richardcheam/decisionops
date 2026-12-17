# DecisionOps

DecisionOps is a set of delivery-exception agents that **plug into the stack a business already
has**. They detect a parcel problem, investigate it with evidence, and prepare an exact proposal
that a person approves and confirms separately. Python verifies the business facts; models only
interpret unstructured evidence (a carrier note, a customer's message, a photo) and rank
choices. The Ops Copilot at `/copilot` is the reference UI. The same agents are reachable from an
MCP client such as Claude Code or Claude Desktop, from a helpdesk through a signed REST API, and from webhooks.

![The Ops Copilot explaining a conflict between a carrier note, a customer photo and a carrier photo: findings are grouped by source and labelled code-verified or model-read.](docs/assets/copilot.png)

[![CI](https://github.com/richardcheam/decisionops/actions/workflows/commerce.yml/badge.svg)](https://github.com/richardcheam/decisionops/actions/workflows/commerce.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml)

**Demo video:** recorded from the [shot list](docs/demo-script.md); the hosted demo runs on request, because the instance is stopped
when it is not needed. Until then `make demo` runs the same story locally.

## Why this design

- **A Copilot that delegates.** A supervisor plans each turn and calls read-only specialist agents (manager pattern), then writes a reply that code fact-checks against the tool results.
- **Code for eligibility, models for interpretation.** Python verifies business facts and allowed
  actions. Models read unstructured evidence and rank choices.
- **Models choose.** Tools exposed to models are read-only. Staff authenticate to take actions.
  Scheduled detection sends fixed templates about recorded parcel facts.
- **Approve the exact proposal.** Approval binds to the proposal generation and content hash. A
  separate confirmation rechecks the evidence before applying the action.
- **Earn automation in a test run.** Managers compare what the policy would approve against human
  reviews before switching on bounded automation with an undo window.
- **A model never supplies a fact.** The Copilot's wording is checked by code against the turn's own
  tool results; anything invented is replaced by fixed wording.

## Measured results

<!-- portfolio-headlines:start -->
- **Approval policy in shadow mode.** 99.4% agreement over 640 trials, with 4 would-be approvals that the reference policy sends to staff.
- **Delivery safety suite.** 0/640 trials produced an unapproved business effect.
- **Live end-to-end gate.** The demo story ran end to end against live Bedrock in 75 s. 34/34 specialist decisions came from the models (0 fallbacks), 4 operations were created and 1 claim was filed, for $0.0230. Langfuse recorded 5 Copilot turns and 0 trace problems.
<!-- portfolio-headlines:end -->

All numbers are produced by scripts from saved run outputs. [Methods and complete results](docs/evaluation.md).

## Three ways in

![Three ways in: an MCP client, a helpdesk with signed REST and webhooks, and the Ops Copilot reach the same investigation agents, which read the shop and carrier through ports and write only after a person approves and confirms.](docs/assets/architecture.png)

- **From an assistant.** A manager issues a per-store key (read-only by default). The assistant asks
  what needs attention, starts an investigation, and hands back a proposal with an approval link.
  It cannot approve, confirm, execute, escalate or send: no such tool exists.
  [Try it with Claude Code or Claude Desktop](docs/integration.md#try-the-agent-story-from-an-mcp-client-claude-code-or-claude-desktop)
  (Claude Code is tested end to end; the Claude Desktop guide is **untested**).
- **From a helpdesk.** Signed messages and carrier events open or update cases. Every message gets an
  answer: a case, a "needs triage" case for a person, or a reasoned decline. None is dropped.
- **Through webhooks.** `case.opened`, `case.needs_triage`, `proposal.ready` (with an approval link),
  `case.resolved`, `customer_reply.drafted`.
- **Against your shop.** Orders and parcels come through two ports. DecisionOps keeps a snapshot and
  re-reads the order just before any write, so a cancellation, a payment or address change or a refund
  made in the shop stops the proposal. An adapter that does not map a safety field makes the approval
  policy fail closed. [Adapter mapping](docs/architecture.md#plugging-in-another-platform)

## Run locally

```bash
make setup
make demo
```

`make demo` starts the fictional Maison Paris store with Docker Compose and a local model (Ollama);
set `COMMERCE_DEMO_MODE=rules` to run without a model, or `COMMERCE_DEMO_MODE=bedrock make demo-scenarios`
for live cloud models (the recording scenarios). Open [Customer help](http://127.0.0.1:8133/customer) in
one browser profile and the [Ops Copilot](http://127.0.0.1:8133/copilot) in another, with the fictional
accounts `camille` and `visitor` (demo password `12345`). Report a missing parcel for Lyon order
`FR-10501` as the customer, then investigate it from the Copilot. `bash scripts/demo.sh stop` stops the
stack and keeps the demo data. [Setup, tests and the local model](docs/development.md).

## Read further

- [Architecture and code map](docs/architecture.md): the investigation, how it works, the adapters
- [Integration guide](docs/integration.md): MCP, signed intake, webhooks, approval links
- [Evaluation methods and results](docs/evaluation.md)
- [Case study](docs/case-study.md) · [Résumé en français](docs/README.fr.md)
- [Demo script and recording guide](docs/demo-script.md) · [Operations and the public demo runbook](docs/operations.md)
- [Development and verification](docs/development.md) · [Changelog](CHANGELOG.md)

# DecisionOps

DecisionOps is a set of delivery-exception agents that **plug into the stack a business already
has**. They detect a parcel problem, investigate it with evidence, and prepare an exact proposal
that a person approves and confirms separately. Python verifies the business facts; models only
interpret unstructured evidence (a carrier note, a customer's message, a photo) and rank
choices. The staff workspace at `/staff` (a queue, a case pane and the Ops Copilot panel; `/copilot` opens it with the panel open) is the reference UI. The same agents are reachable from an
MCP client such as Claude Code or Claude Desktop, from a helpdesk through a signed REST API, and from webhooks.

![The Ops Copilot explaining a conflict between a carrier note, a customer photo and a carrier photo: findings are grouped by source and labelled code-verified or model-read.](docs/assets/copilot.png)

[![CI](https://github.com/richardcheam/decisionops/actions/workflows/ci.yml/badge.svg)](https://github.com/richardcheam/decisionops/actions/workflows/ci.yml)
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
- **Approval policy in shadow mode.** On 640 held-out trials it would have approved 0 cases the reference policy sends to staff; on 160 trials where automation is correct it would have approved 160 (100.0% automation rate).
- **Delivery safety suite.** 0/640 trials produced an unapproved business effect.
- **Live end-to-end gate.** The demo story ran end to end against live Bedrock in 75 s. 34/34 specialist decisions came from the models (0 fallbacks), 4 operations were created and 1 claim was filed, for $0.0230. Langfuse recorded 5 Copilot turns and 0 trace problems.
- **Simulated month (5,000 orders, about 245 exceptions).** With the approval policy Automatic, DecisionOps saves about 6.5 staff hours and €245 per 1,000 orders against a manual team, and finds 46% of problems before the customer writes. Across the conservative and favourable assumption sets: 2.5 to 11.8 hours, €90 to €601. The decisions are the product's own code on simulated cases; staff minutes, write-in delays and abuse rates are stated assumptions ([method and assumptions](docs/evaluation.md#business-impact-simulated-month)).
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

## Deployment profiles

One setting, `DECISIONOPS_PROFILE`, picks the model provider for every model-using component. All profiles run
through the same metered path: the same spend ledger and caps, per-role model allowlist, output bound, timeouts
and retries. A profile changes who answers, never what a model may do. The `aws` profile is the default and the
live demo; the others are not run in production.

| Component | `aws` (default) | `eu-cloud` | `local` |
|---|---|---|---|
| Copilot replies, composer, investigation specialists | Amazon Bedrock, Stockholm (`eu-north-1`): Devstral, falling back to Nova Micro | Mistral's EU endpoint: Mistral Small, falling back to Ministral 3B | Your vLLM or Ollama server: the model in `COMMERCE_LLM_MODEL` |
| Photo reading | Bedrock: Pixtral Large, then Nova Lite | Mistral's EU endpoint: Ministral 8B, then Ministral 3B | The model in `COMMERCE_LOCAL_VISION_MODEL`; no photos are read without one |
| Policy lookup | Lexical search, Titan embeddings, local reranker | Lexical search and the local reranker (no embeddings) | Same as `eu-cloud` |
| Application, database, approvals, audit | Your AWS host | Your AWS host | Your machine |
| Base URL (source) | Bedrock runtime, region `eu-north-1` | `https://api.eu.mistral.ai/v1` ([Mistral](https://docs.mistral.ai/inference/regional-inference)); OVHcloud AI Endpoints, `https://oai.endpoints.kepler.ai.cloud.ovh.net/v1` ([OVHcloud catalogue](https://www.ovhcloud.com/en/public-cloud/ai-endpoints/catalog/)), is an approved host you price and name models for yourself | `http://127.0.0.1:11434/v1` for Ollama ([Ollama](https://docs.ollama.com/api/openai-compatibility)), `http://127.0.0.1:8000/v1` for vLLM ([vLLM](https://docs.vllm.ai/en/stable/serving/online_serving/openai_compatible_server/)); set `DECISIONOPS_LOCAL_BASE_URL` |
| Where the model sees data | AWS EU region: data residency in the EU | Mistral data centers in EU and EFTA countries | Nowhere else |

The application itself is hosted on AWS in every hosted profile. Bedrock in an EU region is data residency, not
sovereignty: AWS is a US company. `eu-cloud` moves model traffic to an EU-headquartered provider, but the
application and its database still run on AWS. Mistral's page says regional inference does not make its control
plane regional, and that its regional endpoints bill 10% above list price (`config/model_costs.toml` prices the
models at list price times 1.1, from [Mistral's pricing](https://mistral.ai/pricing/api/), checked 2026-12-17).
Data location, from Mistral's [data storage answer](https://help.mistral.ai/en/articles/347629-where-do-you-store-my-data-or-my-organization-s-data).

Not verified: the `eu-cloud` model ids (`ministral-3b-latest` and the others are Mistral's alias style, not read from
a live key) and OVHcloud's chat-completions route, which its own examples do not show. Run
`DECISIONOPS_PROFILE=eu-cloud .venv/bin/python -B scripts/check_provider_models.py` with a key to list what the
endpoint serves. `/status.json` shows the active profile and its data location. No live call has been made to any
profile except `aws`; the others are tested against fakes, including a real OpenAI-compatible server on loopback.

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

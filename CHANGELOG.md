# Changelog

Release notes, newest first. The evidence for each release is under `results/` and in git history; the working log of the
milestones was cut from `docs/plan/PROGRESS.md` and is kept at the tag `archive/pre-v1.2-cleanup`.

## After v1.1-rc1 (conversational agent and hardening)

- **The Copilot as a supervisor of named specialists (M19).** One chat plans and delegates to Triage, Investigation agents,
  Evidence reader, Policy lookup, Resolution, Communication and Recovery, shown as a delegation in the activity panel and
  labelled honestly (AI agent, AI model, retrieval or rules). Every reply is checked by code against the turn's own tool
  results (`chat/grounding.verify`); a reply that names anything not in them is replaced by fixed wording. The default
  model is Devstral, with Nova Micro and then fixed wording as fallbacks.
- **Hand-back.** "All replies look good, can you send them?" (or in French) is never answered with a read: the agent says it
  cannot, shows the same drafts again with **Send all (N)** and a Send on each, each bound to its draft's hash.
  "send me the queue" is a read.
- **Approval policy.** Auto-approval only relies on conditions read from a system of record or verified by code (a
  model-read finding sends the case to a person), has an hourly rate brake, and is shown as Manual, Test run (no actions)
  and Automatic. Activation needs 50 reviewed test-run cases and 0 unsafe, unless a manager overrides with a recorded reason.
- **Photos.** Pixtral reads a photo, then Nova Lite, then the "retrying" state; the evidence card and the trace say which
  model read it. The approval page has a separate **Confirm and create** step.
- **Production.** Sized for `c7i-flex.large` (4 GiB) with per-container memory limits and a 2 GiB swap file; the reranker
  runs as one shared service and unloads when idle.

## v1.1-rc1 · plug-in mode

DecisionOps is now a set of delivery-exception agents that plug into an existing stack. The Ops Copilot is the
reference UI; the same agents are reachable from three more doors. Models still choose and never act.

- **Keyed agent MCP server (A).** A per-store key, issued and revocable by a manager, lets an assistant such as Claude
  Desktop read cases, draft replies and claims, and (with a separate scope) start an investigation or prepare a batch,
  audited as `mcp:<key id>`. Keys are read-only by default, have a daily cap and a rate limit, and no tool can approve,
  confirm, execute, escalate or send. Customer-written text comes back quoted as untrusted. Proposals come with a
  one-time **approval link**: opening it approves nothing; an approver decides with a one-time token.
- **Signed intake and webhooks (B, B2).** A helpdesk or carrier sends HMAC-signed messages and events. Every message is
  handled: a case, a "needs triage" case for a person, or a reasoned decline; none is dropped. Webhooks
  (`case.opened`, `case.needs_triage`, `proposal.ready`, `case.resolved`, `customer_reply.drafted`) retry with
  backoff. Webhook auto-investigation is a per-store setting, off by default. Outbound calls pass an SSRF guard.
- **Ports and snapshot (C, C2, C3).** Orders and parcels are read through the shop port; the order tables are a
  snapshot. The port carries status, payment, address and compensations (including refunds made in the shop's back
  office). Just before a write the order is re-read, and a change makes the proposal stale. An adapter that does not
  map a safety field makes the approval policy fail closed.
- **Proved from another host (D).** A scripted MCP client and a webhook receiver run the whole story in the live gate
  against Bedrock; `docs/integration.md` lets you do the same from a real client. The demo stack now runs the agent
  server and the webhook worker.
- **Docs (E).** [`integration.md`](docs/integration.md) covers the three ways in, the adapter mapping and the approval
  flow; the README is organised around them; the demo guide and script follow the new video order.

Evidence is in `results/m17-live-gate/` (live agent stories: MCP story 17 s and webhook story 6 s, 10 of 10 model
answers, 0 fallbacks, $0.006154; Copilot story 34 of 34, $0.017175; full serial suite after part D: 877 passed) and in
`docs/plan/archive/`. The local-receiver exception for webhooks is demo-only and the public deployment refuses to
start with it set. Not yet done: four eyes, GDPR retention and erase, and French intake (v1.1).

## v1.0-rc3 · Ops Copilot

- **Ops Copilot at `/copilot`.** Staff talk to one chat. A model only picks a read-only tool; the answer is a fixed
  card filled from typed results (attention, investigation, evidence with policy citation, proposal, batch, conflict,
  drafts). Approve, confirm, send and file are buttons on the existing endpoints. The earlier workspace is frozen at
  `/staff/classic`.
- **Guided batches.** A batch card always ends with an action: approve all, confirm all, review one by one, try the
  approval policy in Shadow, or check the missing conditions.
- **Platforms through MCP.** `maison-paris-shop` and `demo-carrier` are MCP servers behind two small ports. Write tools
  need a server-verified token for an approved and separately confirmed exact proposal.
- **Cost per step.** The activity panel shows charged model cost per specialist and per case.
- **Clean Langfuse traces.** Every Copilot turn and investigation is one named trace; model calls nest under it; one
  model name per model (the key in `config/model_costs.toml`); a Copilot conversation is one session.
- **Fixes found by the live gate.** The case view no longer freezes if a read conflicts with the worker, and the last
  turns of a session are exported to Langfuse. `scripts/demo.sh` runs on macOS bash 3.2.

Evidence for this release is in `results/m15-live-gate/` and `docs/plan/archive/` (live story: five consecutive green
runs against Bedrock; Langfuse check through its public API).

## v1.0-rc2 · live recording scenarios

- Run `COMMERCE_DEMO_MODE=bedrock make demo-scenarios` to open the localhost
  shop with live cloud models and a fresh set of recording scenarios.
- Show a lost parcel replacement, proactive detection, conflicting
  carrier records, policy shadow decisions, a choice of resolutions, and
  a fictional carrier claim. The [demo guide](docs/demo-script.md) walks through
  the staff and customer views and explains what to look for in Langfuse.
- The demo uses a shared $1 daily model budget. Resetting cases preserves
  spend records. Rules and full-text search remain available during model
  fallback.
- The public Terraform plan defaults to the smaller Stockholm t3.small
  after a local memory rehearsal. AWS provisioning remains owner-run.

## v1.0-rc · public demo release candidate

- **Try the demo** opens a private copy of the fictional Maison Paris shop.
  Report a missing parcel as a customer, then switch to staff to investigate.
  Staff approve the exact proposal and confirm creation separately. The
  customer can see that the shop set aside a replacement.
- A public release can use Bedrock for chat and investigation, judgement,
  fictional image evidence and policy search. One shared budget funds the
  model calls. The shop can still investigate and look up policies in fallback
  mode.
- Caddy provides HTTPS. The owner releases two pinned images and can roll
  back a same-revision release. **System status** shows the current mode,
  budget and published evaluation.

[Owner runbook and live acceptance steps](docs/operations.md#public-demo-owner-runbook)

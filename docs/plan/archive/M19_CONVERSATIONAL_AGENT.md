# M19 · The Copilot as a conversational agent (grounded, verified)

Read this file, `AGENTS.md`, `docs/architecture.md` (Copilot, intent routing, tools)
and the end of `docs/plan/PROGRESS.md`. Do this before the demo recording.

## Why

Live testing on the deployed site (screenshots from the owner):
- "is there anything else?" → "I did not catch what you want to do with that. 8 cases
  need attention." although the screen above shows 3 cases waiting for the person.
- "what is the issue with FR-10504 order?" → "The delivery records for FR-10504 agree."
  although the system knows the full story (lost, carrier-confirmed, replacement
  created, policy §3.1).
- No follow-up, no explanation, no suggested next step. It feels like a command
  router with cards, not an assistant or an agent.

The cause is a deliberate safety choice: the model only picks a tool and code writes
every word. M19 keeps the safety guarantee (nothing invented, nothing acted on) and
adds conversation, explanation and initiative.

## Part 0 · Fix the bugs first (separate small PR)

1. **FR-10504 contradiction** (live site, showcase-free visitor sandbox): the proposal
   card says "created / Replacement created" while the evidence card above shows
   "Carrier: Not checked yet, Stock: Not checked yet" and the activity panel shows
   "Join 5 of 8 conditions met". Find out whether the UI mixes runs (a newer, incomplete
   investigation shown next to an older executed proposal) or whether a replacement was
   created with unverified conditions. If it is the latter, it is a safety bug: stop and
   report before anything else. Either way, the cards must always show one consistent
   run, and a re-investigation after execution must be clearly labelled as such.
2. Copy: never show "Nothing is created until you confirm" under a created result;
   use state-appropriate text.
3. Activity panel: don't start an investigation's activity with "Copilot chose no
   tool"; show what triggered the run (the person's request or a button).
4. Batch card wording: replace "The records do not show: No previous compensation"
   with plain language ("Compensation history not checked yet" / "Stock unknown"),
   and offer the next action.

## Part A · Grounded replies (the model writes, code verifies)

- After tools run, a model composes the reply in natural language **only from the
  structured results of tools called in this conversation** (case state, conditions,
  evidence findings with their sources, proposals, operations, policy clauses).
- **Verifier (code, before display):** extract every order number, case id, amount,
  currency, date, count, condition name, status word and clause id from the reply;
  each must match a value present in the turn's tool results or the conversation
  state. Any mismatch → discard the reply and show the template reply (log the
  rejection with reasons). Untrusted customer text from tools stays quoted and is
  never followed as instructions.
- The cards stay: the reply explains, the cards show the facts and the buttons.
- Language: reply in the person's language (English or French).

## Part B · Conversation memory and agent loop

- Conversation state: the current case, the last batch, the cases on screen, pending
  proposals. "it", "that one", "the next one", "why?", "anything else?" resolve
  against it.
- **Read-only agent loop:** the model may chain read-only tools (get_case, evidence,
  conditions checks, policy search, explain_conflict, attention summary) and start
  investigations only when the person asked (existing intent rules), within a budget
  (max steps per turn, max model cost per turn, wall-clock limit). It never calls
  approve, confirm, execute, send or policy changes: those tools don't exist for it.
- **Initiative:** every reply ends with at most one or two concrete suggested next
  steps (buttons), e.g. "Check the missing conditions on FR-10509, FR-10507,
  FR-10510". Saying "yes" runs it.
- The activity panel shows each step of the loop (tool, model, duration, cost) under
  the turn that triggered it.

## Part C · Models, cost, safety

- Compare models for composing and planning on dev conversations (Nova Micro, Nova
  Lite, Nova 2 Lite, Devstral), pick by faithfulness, helpfulness, latency and cost.
  Spend cap $2 for the milestone.
- All existing refusals stay fixed rules that run before any model call.
- If the model is unavailable or over budget: fall back to today's template replies.
- Tests: the verifier rejects invented numbers, ids, amounts, dates, statuses and
  clause ids; a prompt-injected customer message in tool output can't change a reply's
  facts or trigger a tool; the loop can't exceed its budget; no action tool is
  reachable.

## Part D · Evaluation

- ~40 multi-turn conversations (dev/held-out, frozen; English and French), written
  from the live screenshots' situations: follow-ups ("anything else?", "why?"),
  explanations ("what is the issue with X?"), batches with leftovers, conflicts,
  out-of-scope questions, adversarial turns.
- Metrics: faithfulness (verifier pass rate + an LLM judge checking every claim
  against tool results, judge validated on 20 hand-checked replies), helpfulness
  (judge with a rubric), task completion (did the right tools run), suggestion
  usefulness, refusal correctness, cost and latency per turn.
- Compare: template replies (today) vs grounded agent, per model.
- Report in docs/evaluation.md from frozen results.

## Done when

- Part 0 bugs fixed (and the FR-10504 cause explained).
- The Copilot answers the two screenshot conversations sensibly, with verified facts,
  and proposes useful next steps; the live story gate passes; evaluation reported;
  full serial suite and CI on main green; deployed to the live site.

## Working rules

One PR for Part 0, then one PR per part; CI green on main after each merge; at most
two follow-up rounds per problem; never create or change AWS resources (the owner
redeploys); report in the AGENTS.md format.


## Part B addition (owner, 16 Dec 2026): the Copilot as a supervisor of named specialists

Frame the Copilot explicitly as a supervisor that delegates to named specialists, reusing existing modules:

| Specialist | Reuses | Honest label |
|---|---|---|
| Triage | sweep and queue | rules |
| Investigation agents (Order and Shipment, then join) | `agents/investigation_worker`, `agents/specialists` | AI agent (model-read specialists), rules for the join |
| Evidence reader | OCR and vision, then the code comparison (`domain/address_check.py`) | AI model for the transcription, rules for the comparison |
| Policy lookup | retrieval and reranker | retrieval |
| Resolution | catalogue and cascade | rules and AI model for the cascade |
| Communication | drafts | AI model or template |
| Recovery | carrier claims | rules |

- The activity panel shows each turn as a delegation ("Copilot, Investigation agents, Policy lookup, Resolution, waiting for you"),
  each step labelled AI agent, AI model, retrieval or rules.
- A request that spans specialists ("investigate FR-10509 and draft the customer reply") is planned and delegated in one turn.
- Acting stays with the person or the approval policy: no specialist can approve, create or send (a test tries every name).
- `docs/architecture.md` gets the supervisor diagram.

## Additions from production practice (owner, 16 Dec 2026)

1. **Just-in-time instructions (Parts A and B).** Each specialist's tool result carries its own short guidance for the reply
   (for example: never claim creation without an operation id; describe unverified conditions as "not checked yet"). The
   Copilot's base prompt stays small. The trace logs which instructions were attached to each reply.
2. **Judge calibration (Part D).** Report the LLM judge's agreement with the owner's hand labels (the 20 checked replies, plus
   the open Langfuse labelling queue from M6 if the owner completes it) as the ceiling for every judge-based score.
3. **Online evaluation (after Part D).** Sample live Copilot turns (for example 10%) for automatic judging. Add a small
   monitoring view: verifier rejection rate, template fallbacks, refusals, cost and latency per turn, with an alert threshold
   on the rejection rate. Record the prompt version and the model version on every trace.

Note for later, not to be built now: business-editable procedures, in the spirit of Decagon's Agent Operating Procedures,
validated by code against the safety invariants (an edit may narrow what the agent does, never widen what it may act on).

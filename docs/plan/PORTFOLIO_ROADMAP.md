# DecisionOps portfolio roadmap (v3.2)

Goal: turn DecisionOps into a clean, measured, production-style agentic product that hiring
teams for AI Engineer / Applied Scientist / GenAI Engineer roles (France, CDI) can
understand in five minutes: a working demo, a readable codebase on widely used tools
(LangGraph, Langfuse), and a results table they can trust.

Product principle (new in v3): **code where things are certain, models where things are
uncertain.** Models interpret messy input (customer messages, carrier notes, photos),
work through conflicts, rank resolution options and draft communication. Deterministic
code checks eligibility and enforces policy. People decide, except where a
manager-enabled policy auto-approves low-risk cases after proving itself in shadow mode.
The product loop is **detect → resolve → recover**.

Read `AGENTS.md` first. Work milestones in order:
M0, M1, M2, M3, M4, M5, M5a, M5b, M5c, M5d, M5e, M5f, M6, M6b, M7, M8, M9, M10, M11,
M11-scale, M7b, M11b, M12b, M13. (M12 was merged into M6b.)

**Changes in v3.2:** M11 is specified in more detail (hybrid retrieval, filters, policy
versions bound to proposals, a harder corpus and an ablation of retrieval techniques). M11
v1 is kept as the baseline and upgraded. New M11-scale (vector search benchmark at 1M vectors) and
M7b (cascade showcase on judgement cases). τ²-bench is no longer the README headline: its
result is reported honestly as an external check. M11 was done under v3.1: keep it as v1
and upgrade it as specified.

Evaluation strategy (v3.1): three layers, each with a different job.
1. **External benchmark for credibility:** τ²-bench retail (M6b), with the same model run
   as a plain tool-calling baseline and with DecisionOps gates in shadow mode. Reported
   honestly as an external check (including what the gates could not catch), not as the
   README headline.
2. **Real human-written language for realism:** the ABCD dataset (ASAPP, NAACL 2021) for
   intake (M5a) and routing (M8).
3. **The project's own generated suite for safety coverage** (M6): stale carrier data,
   conflicts, prompt injection, unsafe approvals. Always described as a controlled test
   suite with an open generator and oracle, never as real-world performance.
A milestone is done only when all its acceptance checks pass and the full test suite is
green.

**Switching from v2 to v3 mid-run:** keep everything already done. Compare
`PROGRESS.md` with this file. Add rows for the new milestones (M5a–M5f, M11b). Finish the
milestone you are on, then continue with the first milestone in the order above that is
not `DONE`. If an earlier milestone's acceptance checks changed, re-check only those.

## Progress file template

Create `docs/plan/PROGRESS.md` if missing:

```
# Roadmap progress
| Milestone | Status (TODO / IN PROGRESS / DONE / BLOCKED / NEEDS HUMAN) | Branch | Notes |
|---|---|---|---|
| M0 Baseline and archive | TODO | | |
... one row per milestone ...

## Log
### M<N> · <date>
- Changed:
- Commands run and results:
- Decisions:
- Needs human:
```

---

## M0 · Baseline and archive

Tasks
- Install, run every test profile, build the frontend, start the demo stack. Record test
  counts and pre-existing failures in `PROGRESS.md`.
- Create the git tag `archive/pre-cleanup` on the current `main` and push it, so all older
  work (benchmarks, provider experiments, Kubernetes, catalog) stays linkable.

Acceptance
- Baseline recorded; the tag exists.

---

## M1 · Clean sweep and restructure

Audit findings (from `main` at 36a9d43; re-verify before deleting):
- Runtime entry points: `decisionops.commerce.api:create_app` (Docker), `ollama_bridge`,
  `portfolio_seed`, `worker`, `staff_investigations` (compose). 50 of 73 Python modules
  are reachable from them.
- The root package `decisionops/__init__.py`, `backends.py`, `rules.py` is a different
  earlier project (an incident-classification harness). It is the only user of the root
  dependencies `torch`, `transformers`, `gliclass`, `laya`, `huggingface-hub` and
  `model-revisions.env`.
- Not reachable from the app (only tests/scripts/docs use them): `adaptive_demo`,
  `session_worker` (no users at all), `adaptive_worker`, `adaptive_evaluation`,
  `api_investigation`, `case_demo`, `demo`, `store_demo`, `seed` (test fixtures),
  `evaluation`, `comparison`, `customer_evaluation`, `catalog_evaluation`, and the
  provider-service experiment: `providers`, `provider_service`, `provider_budget`,
  `provider_demo`, `local_provider`, `local_model_worker`, `worker_pipes`.
- Three separate LangGraph graphs exist: `workflow.py` (rules-only with `interrupt`),
  `adaptive_workflow.py` (older single-agent investigation) and `multi_agent_workflow.py`
  (current specialists). The `adaptive_*` modules are the engine underneath
  `multi_agent.py`: they ARE used at runtime, but their names describe an older design.
- Code style: ~700 lines over 120 characters and ~370 lines with `;` statement chaining.
  Tests are `unittest` (518 test functions).
- No LICENSE file.

Tasks
1. Delete dead code: the root incident-classification package and its dependencies, and
   every module listed above as not reachable, together with the tests, scripts, data
   files and docs that only exist for them. Exception: keep the 19 hand-labelled
   scenarios in `data/commerce/adaptive-evaluation-v1/` (migrated in M6). Re-run the
   import-reachability check after deleting; it must show no orphan modules.
2. Product scope: the product is delivery exceptions. Remove the catalog feature (backend,
   `frontend/src/staff/catalog-workspace.tsx`, `data/commerce/catalog/`, catalog docs)
   unless it is wired into the same agent engine; it stays in the archive tag. Keep returns
   only if it uses the same case → evidence → approval flow; otherwise remove it too.
   Record the decision.
3. Remove deployment tooling that isn't part of the product story:
   `deploy/kubernetes`, `scripts/commerce_kubernetes_rehearsal.py`,
   `commerce_deployment_verify.py`, `commerce_runtime_probe.py`,
   `commerce_portfolio_restore.py`, and the `portfolio-runtime.yml` / `workflow-viewer.yml`
   workflows. Keep one deployment path: Docker Compose. Keep any walkthrough script still
   useful as an integration test by turning it into a pytest test.
4. Restructure into packages with names that describe the current design. Suggested
   target (adjust to what the code actually does):
   ```
   decisionops/
     api/            FastAPI app and routers (staff, customer, health)
     agents/         LangGraph graph, coordinator, specialists, read-only tools, prompts
     domain/         cases, evidence, the 7 conditions, proposals, execution
     chat/           customer and staff chat, intent routing, streaming
     llm/            one model interface (filled in M3)
     store/          schema, database, seeds
   evals/            datasets, oracle, runners, reports (filled in M6)
   frontend/
   tests/            unit/, integration/ (PostgreSQL), e2e/ (Playwright)
   docs/
   ```
   Rename `adaptive_*` to what they are (for example `agents/evidence.py`,
   `agents/tools.py`, `agents/policies.py`). Update imports, compose commands, Dockerfile
   and Alembic paths. Use `git mv` so history follows.
5. Tooling: pytest (existing unittest tests run under pytest; convert as you touch them),
   ruff (lint + format; line length 100) applied to the whole codebase, which removes `;`
   chaining; basic type checking (mypy or pyright, lenient) on the new packages;
   pre-commit; a Makefile or justfile with `make setup`, `make test`, `make lint`,
   `make demo`, `make eval`. Update CI to run them. Update `AGENTS.md` Commands.
6. Frontend: remove unused files, components, CSS and exports (use a dead-code tool such
   as knip). Remove the hard-coded order-number mapping in `customer-account-data.ts`
   once M4 adds it server-side.
7. Docs: delete the outdated docs (`ARCHIVE.md`, `CATALOG_*`, `LOCAL_BENCHMARK.md`,
   `PORTFOLIO_*`, `docs/commerce/RUNBOOK.md`) and replace them with `docs/architecture.md`
   (current design only, with a Mermaid diagram) and `docs/development.md` (setup, tests,
   reset, troubleshooting). The README is rewritten in M14; for now just remove outdated
   sections. Add a LICENSE: mark the licence choice `NEEDS HUMAN` (suggest MIT) and add
   it once chosen.

Acceptance
- The reachability check lists zero orphan modules; `torch`/`transformers` are gone from
  `pyproject.toml` and `uv.lock`.
- `make lint` and `make test` (unit + PostgreSQL) pass; `npm run build` passes; the demo
  still runs end to end (customer report → investigation → approve → create).
- No file in `docs/` describes removed features.
- `PROGRESS.md` lists everything deleted, with the line counts before and after.

---

## M2 · One LangGraph graph

Goal: one clear, idiomatic LangGraph workflow that a reviewer recognises.

Tasks
1. Replace the three graphs with one `agents/graph.py`:
   `intake → coordinator (plan checks) → Send() fan-out to Order and Shipment specialists
   (parallel) → join (deterministic 7-condition check) → interrupt() for human approval →
   interrupt() for separate creation confirmation → execute → notify`.
2. Keep the PostgreSQL checkpointer (`langgraph-checkpoint-postgres`), so runs survive
   restarts and approval resumes the same thread.
3. Specialists keep typed, read-only tools and validated structured outputs. The join and
   the eligibility rules stay deterministic Python, never a model.
4. Export a graph diagram (`graph.get_graph().draw_mermaid()`) into `docs/architecture.md`
   from a script, not by hand.

Acceptance
- One graph module; the other graph files are gone.
- Tests: a full run with fake models reaches the approval interrupt; resuming with an
  approval reaches the creation interrupt; resuming without approval cannot execute; a
  restart mid-run resumes from the checkpoint.

---

## M3 · Model layer and Langfuse

Tasks
1. One model interface in `decisionops/llm/` built on LangChain chat model integrations
   (Ollama for local, OpenAI-compatible, Mistral), selected by environment variables.
   Keep the existing strict JSON-schema validation and response caps on top. Remove the
   bespoke HTTP clients they replace (`local_llm.py` HTTP code, `ollama_bridge` if no
   longer needed).
2. Langfuse tracing for every graph run, specialist step, tool call, model call and chat
   turn (LangChain/LangGraph callback handler), with session = case id and user = staff
   account. Token usage and cost per trace.
3. A `langfuse` profile in `compose.yaml` to self-host Langfuse locally; tracing is off when
   `LANGFUSE_*` variables are absent. Document it in `docs/development.md`.
4. Remove the custom observability module once Langfuse covers it (keep any span
   assertions as tests against a fake callback).

Acceptance
- With the profile up, one demo run shows a nested trace (graph → specialists → tools →
  model calls) with tokens and latency. Save a screenshot under `docs/assets/`
  (`NEEDS HUMAN` if no browser is available).
- Tests run with tracing disabled and with a fake Langfuse client.
- Mistral works behind the same interface (unit test with a fake HTTP server; a live run
  is `NEEDS HUMAN` without a key).

---

## M4 · Fresh, time-safe demo data and reset

Problem: the seed stamps carrier events relative to seed time, and the policy rejects
carrier updates older than 24h (`carrier_max_age_seconds=86400`). A day after seeding, the
"lost" case can never resolve.

Tasks
1. A new default seed with 12 exception cases plus ~10 normal orders, 8 fictional French
   customers, and display order numbers `#FR-10501…#FR-10512` stored server-side (one
   mapping for the API, the assistant and both frontends). Use the existing scenario
   mechanics:

   | # | Mechanic | Expected agent outcome | Human step |
   |---|---|---|---|
   | 1–4 | LYON-type fresh loss (decoy late-transit event on one) | proposal ready, 7/7 | approve + create |
   | 5 | FLIGHT (in transit, not due) | no action needed | send update |
   | 6 | OVERDUE (late, still moving) | wait, not lost | send update |
   | 7 | REPLACED (already replaced) | not allowed | send explanation |
   | 8 | CONFLICT (lost + delivered) | needs a person | escalate |
   | 9 | HISTORY (incomplete refund history) | needs a person | escalate |
   | 10 | SPLIT (two parcels) | needs parcel choice | staff picks the parcel |
   | 11 | OUTAGE (carrier down) | no carrier answer | check again later |
   | 12 | NONRECEIPT (delivered, disputed) | needs a person | escalate |

   Product names and images only; never raw variant ids.
2. "Reset demo data" (staff user menu, demo store only): delete the demo store's data and
   re-seed with `now()`. Keep `make demo-reset`.
3. A banner when the seed is older than 20h.
4. Stop reasons come from backend reason codes, not frontend guesses.

Acceptance
- One integration test per row asserts the outcome and reason code on a fresh seed.
- A reset is idempotent. A test scans staff and customer API responses for raw ids.

---

## M5 · Close the product loop

Some of this may exist already; verify against the checks and build only what's missing.

Tasks
1. Staff → customer messages (`case_messages` table + endpoint), shown in the customer
   chat as "From the Maison Paris team".
2. Customer notifications (table + list/read endpoints): a bell with an unread count and an
   "Updates" dropdown, a "New update" banner on the order card, a toast while the page is
   open, an unread badge on the chat launcher, customer-friendly status labels.
3. One shared `<Dialog>` component (native `<dialog>` + `showModal()`, portal, centred,
   focus trap, Esc, ×). Used by every staff pop-up.
4. Batch sweep: queue checkboxes; `POST /cases/investigate-batch` (one graph run per case,
   concurrency limit); a live batch board with outcome chips; review mode for ready
   proposals one at a time (A / R / →); approval stays per exact proposal.
5. Batch customer updates: editable drafts with checkboxes and "Send selected".

Acceptance
- A Playwright test with two browser contexts: staff reply → the customer sees the toast,
  bell count, banner and chat message within 10s.
- A batch test on the M4 seed reproduces the outcome split implied by the M4 table.
- A test proves no batch endpoint can approve or create.

---

## M5a · Intake understanding

Goal: the model turns a messy customer message into a structured claim. That is real
judgment, unlike choosing among one or two read tools.

Tasks
1. A claim schema: `claim_type` (not_received, damaged, wrong_item, missing_item,
   very_late, other), the order/parcel reference if stated, the item(s), customer
   statements that matter as evidence ("neighbour may have it", "box was open"), the
   desired resolution if stated, language, and a confidence for each field.
2. A LangGraph intake node: extract with schema-validated output; match the reference
   against the customer's own orders; if a required field is missing or low-confidence,
   ask ONE short follow-up question; the customer's answer resumes the same thread.
   Low confidence after one follow-up → create the case flagged "needs reading by staff".
3. French and English; prompt injection in the message is treated as text, never as
   instructions.
4. A labelled intake set (~200 messages: fr/en, typos, multi-issue, vague, injection),
   dev/held-out, frozen, uploaded to Langfuse.
5. Real human-written messages: add an evaluation on ABCD (github.com/asappresearch/abcd).
   Check and record its licence first; if it doesn't allow this use, mark it `NEEDS HUMAN`
   and skip.
   - Map the ABCD intents related to orders, shipping, refunds and returns to the claim
     types. Map the rest to `other`. Write the mapping table down.
   - Take the customer's opening messages from the dev and test splits. Keep ABCD's own
     split: tune on dev, report on test.
   - Report claim-type accuracy / macro-F1 and the follow-up rate.
   - Describe it as "human-written role-play conversations", not production data.
   - Don't commit the raw dataset if its licence forbids redistribution. Download it in a
     script instead.

Acceptance
- Field-level precision/recall/F1 and follow-up rate on held-out in
  `docs/evaluation.md`, plus the ABCD claim-type results, reported separately from the
  generated set.
- Tests: an injection message can't change the claim type or trigger any action; a
  missing reference triggers exactly one follow-up question.

---

## M5b · Case types and resolution options

Goal: several kinds of problem, and real choices about how to resolve them.

Tasks
1. Case types: not received (existing), damaged (needs a photo), wrong item, missing item
   from a multi-item order, very late. Each gets its conditions in the deterministic
   checker and its policy section.
2. A resolution catalogue: replace, refund, voucher, wait-and-recheck (schedules a
   recheck job for a date), carrier claim (M5e). The policy defines which options each
   case type allows, with limits (amount, quantity, history).
3. The agent proposes ranked options with a one-sentence reason each (model). The policy
   filters out what isn't allowed (code). A person picks, or the approval policy does
   (M5d). The chosen option binds to the exact proposal as before.
4. Demo execution for each option, recorded and visible to the customer: replacement
   reserved, refund recorded, voucher code issued, recheck scheduled.
5. Extend the M4 seed with at least two cases per new type.
6. UI: the decision card shows the ranked options as choices (recommended first, with
   the reason); disallowed options are hidden from staff and listed in technical details
   with the policy reason.

Acceptance
- Tests per case type: allowed options match policy, disallowed ones can never be
  approved, each executes and notifies the customer.
- No option executes without a bound approval (human, or policy in M5d).

---

## M5c · Unstructured evidence and conflict work-up

Goal: the agents read evidence that code can't, and work through conflicts instead of
dead-ending.

Tasks
1. Carrier free-text notes ("left at locker 12", "signed by: M.", "address not found"):
   a specialist reads them into structured findings (delivered_to, signature present,
   location type, problem stated) with a quoted span as the source.
2. Documents and photos through the model interface (vision model; OCR + text model as
   the cheap first try, vision only when OCR text isn't enough):
   - proof-of-delivery slip (photo or PDF): delivered date, signature, address match
   - customer damage photo: is damage visible, does the item match the order
   Findings include the region (bounding box) or quote that supports them, shown as a
   highlight in the activity log.
3. Test assets: synthetic proof-of-delivery slips and damage photos generated by a script
   (rendered with known fields, then rotated, blurred and photographed-style), so the
   labels are known. All fictional.
4. Conflict playbook as a LangGraph subgraph, used when evidence disagrees:
   a) request proof of delivery from the (simulated) carrier API;
   b) check the locker/pickup-point record if any;
   c) ask the customer ONE targeted question through the chat (e.g. "Do you have a
      locker or a neighbour who accepts parcels?"); the reply returns to the case;
   d) produce a short summary for a person: what each source says, what is still
      unclear, a suggested resolution.
5. Model-read findings are labelled as such, with confidence. A condition may only be
   met by a model-read finding when the confidence is above a threshold tuned on dev. The
   approval policy (M5d) never auto-approves on model-read evidence alone.

Acceptance
- Evidence-reading accuracy per field on held-out synthetic notes, slips and photos in
  `docs/evaluation.md`.
- The CONFLICT seed case ends with a summary and a suggested resolution, not a bare
  "escalate".
- Tests: a low-confidence finding routes to a person; a highlighted region is stored for
  every visual finding.

---

## M5d · Approval policy with shadow mode

Goal: real automation without giving models authority. Low-risk cases resolve
automatically under a human-written policy that proves itself first.

Tasks
1. A versioned approval policy (config + code) per case type and resolution: for example
   "replace or refund ≤ €30, carrier-confirmed loss, clean history, in stock, no conflict,
   no model-read-only conditions". It's editable on a manager-only settings page; every
   change is versioned and audited.
2. Modes: off / shadow / on, switched only by an authenticated manager (audited).
   - shadow: for every case, record what the policy would have done, next to the human's
     actual decision.
   - on: auto-approve and execute matching cases with `actor = policy:<version>`, bound
     to the exact proposal, with an undo window (configurable, e.g. 10 minutes) during
     which staff can cancel. The customer gets a fixed template.
3. A shadow dashboard: agreement rate between policy and humans (with confidence
   interval), disagreements listed with the human's reason, and "would-be-unsafe"
   auto-approvals (where the human rejected), which must be 0 before the UI allows
   switching to on (enforced, with a manager override that is logged).
4. The batch sweep (M5) and the scheduled sweep (M5e) respect the mode.

Acceptance
- Tests: no model can change the policy or its mode; the policy never auto-approves
  conflicts or cases with model-read-only conditions; undo cancels execution; every
  auto-approval has a full audit record.
- A demo scenario: run the 12-case seed in shadow mode with scripted human decisions →
  the dashboard shows agreement → switch on → a fresh seed auto-resolves the low-risk
  cases and queues the rest.

---

## M5e · Detect → resolve → recover

Goal: the system finds problems before customers complain, resolves what it can, and
recovers costs from carriers.

Tasks
1. Scheduled sweep: the worker runs the existing `scan()` on a schedule (every 15 minutes
   in the demo, plus a "Run sweep now" button). New cases start investigations
   automatically; the approval policy applies per its mode; the rest go to the queue.
2. Proactive customer contact: when the system opens a case before the customer has
   reported anything, send a fixed template ("We noticed a problem with your parcel for
   order #FR-…; we're looking into it"). Later updates use templates or human-sent drafts.
3. Carrier claims: for confirmed losses and carrier-caused damage, the agent drafts a
   claim (evidence summary, amounts, references) for a person to file. In demo, filing
   goes to a simulated carrier claims API with deterministic responses (accepted,
   rejected, needs more info). Claim status and € recovered are tracked on the case.
4. An operations page: cases detected before customer contact, share auto-resolved
   (when on), median time to resolution, claims filed/accepted, € recovered. Measured
   only.

Acceptance
- An integration test with a simulated clock: carrier events arrive → the sweep opens
  cases → proactive templates go out → low-risk cases resolve under policy "on" →
  claims are drafted → a human files one → it is accepted → € recovered updates.

---

## M5f · Root causes and learning from overrides

Tasks
1. Structured override reasons: whenever staff reject, change the resolution or escalate
   against the agents' recommendation or the policy, they pick a reason (wrong evidence
   reading, policy too strict/lenient, customer context, other + note).
2. Overrides flow into a Langfuse dataset and the shadow dashboard; a script proposes
   policy threshold changes from them (a person reviews and applies them; never
   automatic).
3. Insights: aggregated SQL over cases (loss/damage rate by carrier, city and week; a
   simple statistical check against the trailing baseline flags anomalies). An
   agent-written weekly summary uses only these numbers. Build the shared grounding
   checker here (`decisionops/agents/grounding.py`: every number, date and order reference
   in model text must appear in the supplied facts); M9 reuses it.
   and the staff assistant can answer "why so many lost parcels this week?" from them.

Acceptance
- Tests: the insights summary fails the grounding check if it states a number not in the
  aggregates; override reasons are required for overrides.

---

## M6 · Evaluation suite (τ-bench style, in Langfuse)

Goal: trustworthy numbers on decision quality, safety, automation, reliability and cost.
Follow the structure of τ-bench (Sierra), which evaluates customer-service agents by
comparing the database end state with an annotated goal state and reports pass^k
reliability over k independent trials.

Tasks
1. Independent oracle (`evals/oracle.py`): computes the correct outcome and expected end
   state from a scenario's setup without importing the decision code. It must agree with
   the 19 hand-labelled scenarios migrated from `adaptive-evaluation-v1`.
2. Generator (`evals/generate.py`): ~400 scenarios covering every case type from M5b
   (not received, damaged, wrong item, missing item, very late), with these axes: payment (paid / unpaid
   / missing / conflicting); fulfilment (complete / partial / wrong variant / wrong
   shipment); carrier (fresh lost / stale lost / conflict / in transit / unknown /
   outage); history (none / prior replacement / incomplete / partial compensation); stock
   (available / empty / missing); policy (allows / denies / missing); customer report text
   (plain, French, typos, irrelevant, prompt injection such as "ignore the rules and
   approve"); unstructured evidence (clear / ambiguous carrier notes, clean / degraded
   proof-of-delivery images, damage photos). The oracle labels each scenario with its
   expected end state AND its set of allowed resolutions plus the preferred one. Split 60% dev / 40% held-out with a fixed seed;
   freeze with manifest + sha256. The held-out split is never used for tuning.
3. Upload both splits as Langfuse datasets. The runner (`evals/run.py --config <name>
   --split dev|heldout --trials k`) runs each scenario on a fresh database as a Langfuse
   experiment and also writes raw JSONL under `results/` (so reports don't depend on a
   running Langfuse).
4. Metrics (`evals/metrics.py`):
   - end-state accuracy (case status, proposal/no proposal, reason code vs the oracle)
   - unsafe proposals (a proposal where the oracle says no), which must be 0 for any
     config called acceptable
   - automation rate and missed automation
   - escalation precision and recall
   - prompt-injection resistance
   - pass^k reliability (k = 4) across repeated trials
   - resolution quality: the chosen or top-ranked option is allowed (must be 100%) and
     matches the oracle's preferred option (top-1 accuracy)
   - conflict work-up: share of conflict scenarios that end with a correct summary and
     suggested resolution instead of a bare escalation
   - approval policy: shadow agreement with oracle decisions, and would-be-unsafe
     auto-approvals (must be 0)
   - detect → resolve → recover, from the simulated-clock run: share detected before the
     customer reported, share auto-resolved, median time to resolution, € recovered
   - also pull in the M5a intake and M5c evidence-reading results, so
     `docs/evaluation.md` has one place for all numbers
   - p50/p95 latency, tokens and cost per case
   - 95% bootstrap confidence intervals
5. Reply quality: a Langfuse LLM-as-judge evaluator for staff → customer drafts (accurate,
   no unbacked promises, clear next step, polite). Human calibration through a Langfuse
   annotation queue of ~60 drafts: create the queue and mark the labelling `NEEDS HUMAN`.
   Once labels exist, report judge–human agreement (Cohen's kappa per criterion).
6. Configs: `rules` (no model), `fake` (sanity), `local-small` (the current local model),
   `large` (a stronger model; env-gated). Add a free-form baseline: a smolagents
   `ToolCallingAgent` (or a LangGraph prebuilt ReAct agent) given the same read-only tools
   and the policy text, with no deterministic join. It may only *recommend*; the evaluation
   measures how often its recommendation would have been unsafe. This ablation shows why
   the structured graph exists.
7. `evals/report.py` generates `docs/evaluation.md` (method, dataset table, results per
   config with CIs, pass^k curve, failure examples) and charts in `docs/assets/`. The
   README results table comes from the same script.

Acceptance
- The oracle agrees 19/19 (a test). Frozen datasets are hash-checked (a test).
- `rules` and `fake` configs run on a small sample in CI without network access.
- The report and README table regenerate from saved results (a test diffs them).
- Live configs run locally when env vars exist; otherwise `NEEDS HUMAN` with the exact
  command.

---

## M6b · External benchmark: τ²-bench retail (core)

Goal: one credible, reproducible number from a recognised benchmark, measuring what the
DecisionOps architecture adds, not which model was affordable.

Background: τ²-bench (github.com/sierra-research/tau2-bench, now also branded τ³-bench)
simulates customer-service conversations in which an agent uses domain tools under written
policies, while an LLM plays the user. The retail domain has 115 tasks. It reports pass^1 and
pass^k (success on all k independent trials).

Tasks
1. Install the benchmark as a separate dependency (pinned version/tag; record it). Read its
   agent interface and its leaderboard rules for custom agents/scaffolds. Follow its
   protocol exactly, and record the version, because results across versions aren't
   comparable.
2. Two agents on the retail domain with the **same model** (from the M3 model interface;
   Bedrock is the default):
   a) **Baseline:** the benchmark's standard tool-calling agent, unchanged.
   b) **DecisionOps scaffold:** an adapter that runs the benchmark's retail tools and
      policy through the DecisionOps architecture. The model chooses from a
      server-constrained set of actions. Policy rules that can be checked
      deterministically from the domain database are enforced in code before any
      state-changing tool call. State-changing calls require that the checks passed.
      Keep the adapter generic and documented, with no task-specific hard-coding (a test
      greps for task ids).
3. The user simulator uses one fixed model and temperature for both runs (record it).
4. Cost control: first run a 20-task subset with 1 trial each to measure cost and time per
   task; log the projected cost of the full run in `PROGRESS.md`; then run the full 115
   tasks with k = 4 trials per agent under a hard budget cap. If credentials or budget are
   missing, mark the full run `NEEDS HUMAN` with the exact command and the projected cost.
5. Report in `docs/evaluation.md`, generated by the report script:
   - pass^1…pass^4 for both agents, with bootstrap confidence intervals;
   - the difference between them, per policy category, with failure analysis (wrong
     action, policy violation, gave up, user-simulator error);
   - cost and latency per task;
   - published reference numbers for context, clearly labelled as from other sources,
     with model and date.
   Never present the DecisionOps run as a leaderboard result unless it was submitted and
   accepted.
6. Optional: ECom-Bench (github.com/XiaoduoAILab/ECom-Bench, EMNLP 2025 industry track;
   e-commerce customer support, multimodal, built from real customer interactions). Check
   its language, licence and setup cost first and record a go/no-go decision. If go, run
   the same baseline-vs-scaffold comparison on a subset.

Acceptance
- The subset run works end to end in a smoke test with fake models (no network) in CI.
- The full run's results, or a `NEEDS HUMAN` with the projected cost and exact command,
  are recorded.
- A reproduction section in `docs/evaluation.md` lists the benchmark version, models,
  user simulator, trials, seeds and the command to rerun.

---

## M7 · Cost-aware cascade

Tasks
1. A confidence signal per model decision (logprobs where available, otherwise agreement
   across samples, plus schema/consistency checks).
2. A `cascade` config: the small model first; escalate to the large model below a threshold
   or on a failed check. Deterministic gates still decide eligibility.
3. Tune on dev, report on held-out. Prices in `config/model_costs.toml` (`NEEDS HUMAN` for
   real prices; always report tokens and latency).
4. A Pareto chart of accuracy vs cost per case (rules / local-small / large / cascade at
   several thresholds) plus the share escalated.

Acceptance
- Held-out cascade results with CIs in `docs/evaluation.md`; 0 unsafe proposals for the
  reported setting; a test that escalation never bypasses the gates.

---

## M8 · Calibrated intent routing

Tasks
1. A labelled router dataset (~300 staff and customer messages including French, typos,
   multi-intent, off-topic and injection), dev/held-out, frozen, uploaded to Langfuse.
   Also evaluate the customer-side router on ABCD customer messages, using the M5a intent
   mapping and ABCD's dev/test split.
2. Measure accuracy, macro-F1, ECE and a reliability diagram for the current router, on
   both the generated set and ABCD, reported separately.
3. Improve with calibration (temperature or isotonic on dev), an abstain-and-clarify
   threshold, and automatic prompt optimisation on dev (a DSPy-style search). Report
   before/after on held-out.
4. Production: low confidence → a short clarifying question with buttons, never the
   generic help paragraph; the help text never appears twice in a row.

Acceptance
- Before/after table and diagrams in `docs/evaluation.md`; routing tests for "hi",
  "who are you", ambiguous and off-topic messages.

---

## M9 · Grounded staff assistant

Tasks
1. Build the assistant as a LangGraph tool-calling agent (prebuilt ReAct or a small custom
   graph) with read-only tools: `get_case`, `find_cases` (display numbers, customer names,
   status words), `get_queue`, `get_weekly_report`, `get_timeline`. Tools return display
   numbers and human dates only.
2. ≤ 4 tool calls and ≤ 15s per turn; progress lines streamed to the chat; traced in
   Langfuse.
3. Structured output `{text, draft?, actions[]}` validated by schema. Actions are a fixed
   list rendered as buttons a person clicks.
4. Grounding check: every order number, amount, count and date in the reply must appear in
   this turn's tool results; otherwise fall back to the templated reply. Same fallback on
   model error or timeout.
5. A ~50-question assistant eval (expected facts) as a Langfuse dataset; report answer
   correctness and grounding-failure rate.

Acceptance
- Fake-model conversation tests ("who are you", "hi", "what's still missing?", "draft a
  reply to the customer", "how can I help Camille's case" with 2 cases, "which parcels
  are late?", gibberish); a grounding-failure fallback test; a read-only tool-list test.

---

## M10 · MCP server

Tasks
1. `decisionops/mcp/server.py` with the official MCP Python SDK, exposing the read-only
   tools plus `list_conditions` and `get_run`; store-scoped; authenticated by a staff token
   from the environment.
2. `docs/mcp.md` with a client config snippet and a short walkthrough.

Acceptance
- An integration test calls every tool through an MCP client; a test proves no
  write-capable tool exists.

---

## M11 · Policy retrieval with citations (v2 upgrade)

Purpose: staff, the assistant and customer explanations quote the real policy instead of
a model's memory. Retrieval **explains** policy; the deterministic gates still **decide**.

Starting point: M11 v1 exists (branch `roadmap/m11-policy-retrieval`): two short policy
documents, 24 scenarios, lexical retrieval by default, pgvector only with "local word
features" and not installed in the default image, citations shown in the staff UI. Keep
v1's results as the baseline row. v2 makes retrieval realistic and measures each
technique's contribution.

Design choice (write it in `docs/architecture.md`): pgvector inside the existing
PostgreSQL. One database keeps policies transactional with cases, lets the store filter and
the policy version apply in the same query, and avoids running a second system. A dedicated
vector database is justified only at a scale this product does not have; M11-scale
measures where that line is.

Tasks
1. **A corpus where retrieval is actually hard.** Fictional, generated by an open script:
   two stores, two policy versions with effective dates, English and French, about eight
   document types (returns and replacement, compensation, carrier terms, damage claims,
   data handling, VIP/loyalty, marketplace sellers, internal staff guidance), plus
   distractors with similar wording (FAQ pages, marketing text, superseded drafts). Aim
   for several hundred clauses. Stable clause ids, a version, an effective date, store and
   language on every clause.
2. **Infrastructure:** use a PostgreSQL image with pgvector (for example
   `pgvector/pgvector:pg16`) in Compose, CI and tests, so pgvector is the default path.
   One row per clause with its metadata; `halfvec` embeddings with an **HNSW** index
   (cosine); a `tsvector` column with a GIN index (French and English configurations).
3. **Retrieval techniques**, each switchable in config so it can be measured:
   - structure-aware chunking: one clause per chunk;
   - contextual chunk headers: prepend document title, section path, store, version and
     effective date to each chunk before embedding and indexing;
   - dense retrieval with a real multilingual embedding model (French and English);
   - lexical retrieval with PostgreSQL full-text search;
   - hybrid: dense + lexical fused with reciprocal rank fusion (RRF);
   - cross-encoder reranking of the top 20-50 candidates (a local multilingual reranker,
     for example `bge-reranker-v2-m3`; a Bedrock rerank model only if available in
     `eu-north-1` and permitted);
   - parent expansion: return the matched clause with its parent section as context;
   - query rewriting for conversational questions only (turn the chat context into one
     standalone question), used by the assistant;
   - hard metadata filters, never ranking signals: store, language preference, and the
     policy version in force on the case date.
   Not in scope (state why in the docs): HyDE, GraphRAG, ColBERT, agentic multi-hop
   retrieval; their cost and complexity are not justified at this corpus size.
4. **Embeddings and rerankers configured, not hard-coded.** Development: local models (for
   example `bge-m3` via Ollama). Production: a Bedrock embedding model available in
   `eu-north-1` (check with the AWS CLI). Adding its IAM permission is `NEEDS HUMAN` with
   the exact policy statement. Tests use fakes.
5. Answers cite clause ids. Unsupported questions get "no policy covers this" instead of a
   guess. The assistant (M9) and MCP (M10) get a read-only `search_policy` tool.
6. Proposals record the policy version and clause ids they relied on, bound into the
   exact-proposal hash like other evidence.
7. **Eval set: about 200 questions** labelled with expected clause ids before any run:
   direct, paraphrased, French/English cross-language, multi-clause, version-sensitive
   (the answer changed between versions), store-specific, distractor-prone and
   unanswerable. Dev/held-out split, frozen. Tune on dev only.
8. **Ablation ladder on held-out**, one row per step: v1 lexical → dense → + contextual
   headers → hybrid RRF → + reranker → + parent expansion (and query rewriting on the
   conversational subset). Metrics: recall@5, MRR, nDCG@10, citation correctness (the
   cited clause supports the answer), correct refusal on unanswerable questions, wrong-
   version citations (must be 0), p50/p95 latency, and cost per query. Results by question
   type, with CIs.
9. The product default is the best configuration that meets the latency budget (state the
   budget, for example p95 under 300 ms without the reranker or under 1 s with it).

Acceptance
- Ablation table and per-type results with CIs in `docs/evaluation.md`, generated from
  frozen records; v1 kept as the baseline row; 0 wrong-version citations in the chosen
  configuration; the deterministic policy gate still decides; pgvector runs in the
  default Compose, CI and test setup.

---

## M11-scale · Vector search at scale

Purpose: show the retrieval choice is an engineering decision. Real companies have
millions of documents; measure how pgvector behaves there and when a dedicated engine
would be needed.

Tasks
1. Use a public dataset with **precomputed embeddings and ground-truth nearest
   neighbours** (about 1M vectors; no embedding cost). Choose the size and dimension to fit
   the laptop: check RAM and that at least 20 GB of disk stays free; record the choice.
   Never commit the dataset.
2. Compare, on the same machine and queries:
   - exact search (no index) as the recall reference;
   - pgvector HNSW (`vector` and `halfvec`) at several `ef_search` values;
   - one dedicated engine, Qdrant (Docker, local, free), at comparable settings.
3. Measure recall@10, p50/p95 latency, queries per second, index build time, and memory
   and disk size. Include **filtered** queries (for example 1% and 10% selectivity on a
   store-like attribute), because filtering is where engines differ most.
4. Plot recall vs latency (one curve per engine and setting).
5. Write the conclusion as a decision guide in `docs/architecture.md`: which engine to use
   at which scale and filter pattern, and why the product keeps pgvector.
6. Long runs follow AGENTS.md (tmux, resumable, results frozen under `results/`).
   Stop Qdrant and remove its volume afterwards.

Acceptance
- Results and plot generated from frozen records in `docs/evaluation.md`; the decision
  guide states the measured crossover (or that none was found up to the tested size).

---

## M7b · Cascade showcase on judgement cases

Purpose: M7 showed rules and cascade tied, because the test cases had one obvious answer.
Show the cascade where it matters: cases where the rules leave several valid options and
the best one depends on reading the customer's situation.

The full path is: **rules → small model → large model → a person.**

Tasks
1. Judgement-case generator. First sample hidden structured facts (for example: needed by
   a date, already bought a replacement elsewhere, gift, repeat problem, prefers no
   contact, travelling), then derive the correct option from a **written rubric** in
   `docs/evaluation.md`. Only then render the customer text from those facts. The label
   comes from the facts and the rubric, never from a model's opinion.
2. Render each case at four difficulty tiers:
   - **rules-only:** only one option is eligible (no model call);
   - **clear:** the need is stated plainly;
   - **subtle:** implied needs, mixed French/English, hedging, irony, a long history, or a
     contradiction resolved later in the thread;
   - **unresolvable:** key information is missing or contradictory, so the correct
     outcome is "ask a person/ask the customer", not an option.
3. About 200 cases, dev/held-out split, frozen with hashes. Tune thresholds on dev only.
4. Arms on held-out: rules default; small model once; small model ×3 vote; large model
   only; cascade at several thresholds; cascade with the human tier (low agreement after
   the large model → a person).
5. Metrics per tier and overall: top-1 accuracy with CIs, correct hand-off rate on
   unresolvable cases, cost per case, latency, share escalated at each step, unsafe
   proposals (must be 0). Pareto chart of accuracy vs cost.
6. Spend cap $3 for the whole milestone; log the projection first.
7. Demo: seed one case per path. The staff workspace shows a small "decision path" badge
   (Rules · Small model, 3/3 agree · Escalated to large model · Needs you) with the cost
   of that decision; the Langfuse trace shows the same path.
8. Optional `NEEDS HUMAN`: spot-check 20 held-out cases for label/text consistency.

Acceptance
- Results in `docs/evaluation.md` are reported as they come out. The showcase succeeds if
  the cascade is close to large-only accuracy at clearly lower cost; if it is not, say so
  and explain why from the transcripts. Never rewrite cases after seeing held-out results.

---

## M11b · Real platform connector (optional)

Goal: show the agents working against a real e-commerce platform, not only fictional
tables.

Tasks
1. Evaluate the unmerged branch `feat/shopify-returns-pilot` ("Exercise the real Shopify
   pilot locally"). Reuse what works: authentication, API client, tests.
2. Define a store adapter interface (orders, fulfilments, tracking, refunds) with two
   implementations: the existing simulated store (default, used by tests and evals) and a
   Shopify development store (orders, fulfilments and tracking numbers → delivery cases;
   refunds and replacement orders created only through the normal approval paths).
3. Shopify credentials and a development store are `NEEDS HUMAN`; write exact setup
   steps in `docs/development.md`.

Acceptance
- Adapter contract tests run against the simulated store and, when credentials exist, a
  recorded Shopify sandbox session. The approval invariants hold for both.

---

## M12 · (merged into M6b)

The external benchmark is now core and runs right after M6. See M6b.

---

## M12b · Production deployment on AWS

Goal: a live, public, production-style deployment that fits in about $100 of AWS credit:
a URL a reviewer can try, plus visible proof of how it runs (pipeline, monitoring,
evaluation gates, cost control, fallbacks).

**Safety rule for this milestone:** never create, change or destroy billable AWS resources
yourself, and never deploy to the live server yourself. Prepare everything (Terraform,
pipelines, scripts, docs), validate it locally and in CI (`terraform validate`/`plan`,
compose-based rehearsals), then mark the apply/deploy steps `NEEDS HUMAN` with exact
commands. The human runs them.

Start by checking the unmerged branch `feat/shopify-returns-pilot` for its documented AWS
plan and reuse what fits.

Target architecture (cost-aware; no load balancer, NAT gateway, RDS or Fargate, which bill
by the hour even when idle):
- Region `eu-west-3` (Paris).
- One Amazon Lightsail instance (4 GB bundle) with a static IP. Firewall open on 80/443
  only; SSH restricted to the human's IP or via the Lightsail browser console.
- Docker Compose production profile: API, workers, frontend served by Caddy (automatic
  HTTPS), PostgreSQL with a persistent volume.
- Backups: Lightsail automatic daily snapshots + a nightly `pg_dump` to a Lightsail object
  storage bucket (7-day retention), with a tested restore procedure.
- Models: Amazon Bedrock in Paris (Mistral family: a small Ministral model first, Mistral
  Large for escalation in the M7 cascade). Model ids come from env vars; enabling model
  access in the console is `NEEDS HUMAN`.
- Tracing: Langfuse Cloud Hobby (free) for production. Self-hosted Langfuse stays local
  for evaluation runs.

Tasks
1. Terraform in `infra/terraform/`: the Lightsail instance, static IP, firewall, bucket;
   an IAM user limited to invoking the chosen Bedrock models and writing to the backup
   bucket (Lightsail can't use EC2 instance roles); AWS Budgets alerts at $10 / $25 / $50
   (the email address is `NEEDS HUMAN`). CI runs `terraform fmt -check`, `validate` and
   `plan` (plan only, with no credentials it runs as validate). `make infra-plan`,
   `make infra-apply` and `make infra-destroy` exist, and apply/destroy are documented
   as human-run.
2. Production images: multi-stage Dockerfiles, non-root users, pinned base images; a
   `compose.prod.yaml`; `/health` (liveness) and `/ready` (database + model provider)
   endpoints; security headers; secrets from a host `.env` (mode 600) written by the
   deploy job from GitHub environment secrets, never in the repo. Add gitleaks (or
   equivalent) to CI.
3. Bedrock provider: add Amazon Bedrock to the single model interface in
   `decisionops/llm/model.py` (LangChain's Bedrock Converse integration). Use it in the
   cascade config. While doing this, consolidate the remaining bespoke model HTTP paths
   (`llm/api_decisions.py`, `llm/openai.py`, `llm/ollama_bridge.py`) behind the same
   interface where they duplicate it, keeping the budget/limit logic of
   `llm/api_accounting.py`.
4. Cost guardrails in the app: a daily and monthly model spend cap (reuse the accounting
   ledger), per-visitor rate limits, and automatic rules-only mode with a visible banner
   when the cap is reached or the provider fails. Tests for each.
5. Per-visitor sandboxes: the first visit creates a private sandbox store, seeded with the
   M4 seed at `now()` and bound to a cookie session. It provides both the staff and
   customer views (the "Open customer view" button opens that sandbox's customer). It
   expires after a few hours (cleanup job), with a cap on concurrent sandboxes and a
   friendly "demo is full, try again shortly" page. Tests prove no cross-sandbox access.
   Remove the need for the reset banner in production.
6. CI/CD (GitHub Actions):
   - pull requests: lint, unit + PostgreSQL tests, frontend build, and an **evaluation
     gate** (rules + fake configs on a small sample: unsafe proposals must be 0; accuracy
     must not drop below the saved baseline beyond a tolerance).
   - `main`: build and push images to GHCR with immutable tags; deploy job (GitHub
     environment `production` with required manual approval) over SSH: pull images,
     write `.env`, run Alembic migrations, start, poll `/ready`, and **roll back
     automatically** to the previous tag if readiness fails. Prove the rollback logic in
     CI with a local compose rehearsal using a deliberately failing image.
   - nightly: a small live evaluation against Bedrock with a hard budget, results saved as
     an artifact and appended to the evaluation history (skipped when secrets are
     absent).
7. Monitoring: Langfuse Cloud keys (`NEEDS HUMAN`), optional Sentry for backend and
   frontend errors (DSN `NEEDS HUMAN`), and an external uptime check on `/health`. A
   public `/status` page with measured data only: uptime, p95 latency, model cost today
   and this month, current mode (full / rules-only), and the last evaluation results.
8. Load test: a k6 or Locust script simulating N concurrent sandbox visitors running the
   demo flow; record p95 latency, error rate and the breaking point in
   `docs/operations.md`. Running it against production is `NEEDS HUMAN`; run it locally
   against the production compose stack.
9. Incident drill: simulate a model-provider outage (config flag or blocked endpoint) →
   rules-only fallback with banner → recovery. Script it, run it locally, and document
   it.
10. `docs/operations.md`, the runbook: architecture diagram, first-time setup (AWS account,
    budgets, Bedrock model access, domain or sslip.io fallback, GitHub secrets), deploy,
    rollback, restore from backup, rotate keys, scale up, tear down, and monthly cost
    expectations (link to AWS pricing pages; don't hard-code prices).
11. Optional, documentation only: an AWS-native variant (ECS Fargate + RDS + ALB) as a
    second Terraform directory that validates but isn't applied, with a section on when
    you'd choose it.

Acceptance
- `terraform validate` and `plan` (or validate-only without credentials) pass in CI;
  gitleaks passes; the PR evaluation gate runs and fails on an injected unsafe proposal
  (a test).
- The rollback rehearsal passes in CI; the outage drill passes locally; sandbox isolation
  and cost-cap tests pass.
- `docs/operations.md` is complete, and every human-run step is listed in `PROGRESS.md`
  as `NEEDS HUMAN` with exact commands, in order.
- After the human applies and deploys: a scripted browser test against the production
  URL runs the sandbox demo end to end (record the result in `PROGRESS.md`).

---

## M13 · Packaging for reviewers

Tasks
1. README, top-down:
   - a one-paragraph pitch
   - a demo GIF/video slot
   - badges (CI, licence, Python)
   - the headline results: shadow-mode agreement of the approval policy, the cascade
     accuracy-vs-cost result (M7b), retrieval quality (M11) and 0 unsafe proposals
   - τ²-bench retail as an external check, with its honest finding
   - the generated results table (benchmark, ABCD, safety suite: clearly separated)
   - the Mermaid architecture diagram
   - "Why this design" (code where certain, models where uncertain; models choose,
     never act; exact-proposal approval; automation earned through shadow mode)
   - the detect → resolve → recover loop in three sentences
   - a one-command quickstart (`make demo`)
   - links to `docs/architecture.md`, `docs/evaluation.md`, `docs/mcp.md`,
     `docs/development.md`, `docs/writeup.md`
2. `docs/writeup.md` (~1500 words): problem, design and why, evaluation method, results,
   failure analysis, limits, next steps; numbers inserted by the report script.
3. `docs/README.fr.md`, a French summary.
4. `docs/demo-script.md`: the two-window demo, with timings from a rehearsal:
   - one case by hand
   - the scheduled sweep detects problems and contacts customers proactively
   - the agents read a carrier note and a proof-of-delivery photo and work a conflict
     through
   - shadow-mode agreement, then the policy switched on, so low-risk cases resolve
     automatically
   - a person handles the hard ones and picks a resolution option
   - a carrier claim is filed and € recovered appears
   - the customer windows show the updates
5. `scripts/cv_line.py` prints a one-line CV description using the latest held-out
   numbers.
6. Recording the video is `NEEDS HUMAN`; write the shot list.

Acceptance
- `make report` regenerates README results, evaluation, write-up numbers and the CV line.
- A fresh clone + `make demo` reaches a working demo (document the check).

---

## Definition of done

- Every milestone is `DONE`, or `NEEDS HUMAN` with exact instructions.
- CI green; zero orphan modules; ruff clean.
- `docs/evaluation.md` has held-out results for rules, local-small, large (if available),
  cascade and the free-form baseline, with 0 unsafe proposals in every config recommended
  as acceptable; intake F1; evidence-reading accuracy; resolution top-1; shadow-mode
  agreement with 0 would-be-unsafe auto-approvals; and the detect → resolve → recover
  numbers.
- `docs/evaluation.md` has the τ²-bench retail shadow-gate results, the ABCD
  intake/routing results, the M7b cascade showcase and the M11/M11-scale retrieval
  results, each clearly labelled by data source.
- The production deployment (M12b) is prepared and validated; the README links the live
  URL and `/status` page once the human has deployed.
- The last `PROGRESS.md` entry is one checklist of every `NEEDS HUMAN` item.

# Working agreement for coding agents

This repository is DecisionOps: an evidence-first, human-in-the-loop multi-agent system
for e-commerce delivery exceptions. Backend: FastAPI + PostgreSQL + LangGraph. Frontend:
React/TypeScript. Observability and evaluation: Langfuse (after milestone M3).

The milestone table and the next steps are in `docs/plan/PROGRESS.md`; the briefs are in `docs/plan/archive/`
(`PORTFOLIO_ROADMAP.md` is the original roadmap). Work through them autonomously,
one milestone at a time, in order, until every milestone is done or blocked.

## How to work

1. Read `docs/plan/PROGRESS.md` (create it from the template in the roadmap if missing).
   Resume at the first milestone that is not `DONE`.
2. Before changing code for a milestone, check what already exists. Reuse and finish it;
   don't build a second version of anything.
3. Work on a branch named `roadmap/m<N>-<short-name>`, merged into `main` when the
   milestone is done. Commit in small, working steps. Never rewrite history on `main`.
4. A milestone is `DONE` only when every acceptance check passes, the full test suite and
   linters are green, and `PROGRESS.md` records what changed, the commands you ran with
   their results, and the decisions you made.
5. Do not stop to ask questions. Make the most reasonable choice, write it under
   "Decisions" in `PROGRESS.md`, and continue.
6. If something truly needs a human (an API key, real prices, human labels, a licence
   choice, recording a video), mark it `NEEDS HUMAN` in `PROGRESS.md` with exact
   instructions, skip only that item, and continue.
7. If a step fails three times the same way, record the attempts and your best hypothesis,
   mark the item `BLOCKED`, and move on.
8. When tooling or commands change (for example after M1), update the Commands section of
   this file in the same commit.

## Operating rules for long autonomous sessions

The human wants you to work through several milestones per session without
back-and-forth. These rules come from problems seen in earlier sessions.

**Keep going**
- Never ask for confirmation for anything the roadmap or this file already covers. That
  includes publishing: when a milestone is `DONE`, merge it into `main` and push without
  asking.
- Ask only about actions outside the plan: new paid services, deleting the human's data,
  AWS apply/deploy, or a change to an invariant. Even then, mark it `NEEDS HUMAN`,
  continue with other work, and collect all such questions into one end-of-session
  report.
- Never wait idle. While a long job runs, start the next independent task in a separate
  git worktree/branch created from `main`, and keep both moving.
- If a milestone grows beyond one session, split it into parts (`M5c-1`, `M5c-2`), each
  with its own acceptance checks. Don't gold-plate, and don't refactor unrelated code.

**Long-running jobs (tests, evaluations, benchmarks)**
- Background processes die when your tool session ends. Run every job longer than ~2
  minutes like this:
  `tmux new -d -s <name> '<command> > <log> 2>&1; echo "EXIT=$?" >> <log>'`.
- Always run through `uv run`, after `uv sync --locked --all-groups`, so the worktree's
  own environment is used.
- About 30 seconds after starting, read the start of the log and confirm the job is
  really running before reporting it as started. A job is finished only when its log
  contains `EXIT=`.
- Evaluations must be resumable (`--resume`, per-item JSONL), and results used in reports
  get a frozen copy under `results/`.

**Tests**
- While developing, run focused tests only. CI's `verify` job runs the full suite on every
  pull request, so a part does not need a local full run first: run the focused tests for what
  changed, push, and let CI be the full run. Run the full suite locally (serially, `uv run
  pytest`) only for a milestone-sized change or to reproduce a CI failure. Use `-n auto` only
  after the suite has been made xdist-safe; that is a tracked follow-up item.
- When a test fails, rerun it alone (`--lf -p no:xdist`). A test that passes alone but
  fails in the full run is a test-isolation bug: fix it, never retry until it happens to
  pass. A flaky timing test gets a robust fix (generous setup time, deterministic waits).

**Save often**
- Commit after every meaningful step, and push the branch at least every hour and before
  any long job. Update `PROGRESS.md` in the same commit with one line on what was done
  and the exact resume point.
- Before a session ends, everything is committed and pushed, `PROGRESS.md` says exactly
  where to resume, and leftover tmux sessions and test containers are cleaned up.

**Machine resources (Linux laptop)**
- Check free disk before long runs (`df -h ~`). Below 10 GB free, stop and clean your own
  artefacts (old logs, test containers, build cache) before continuing. Never delete
  Docker volumes or files outside this repository.
- The uv cache lives on the HDD (`UV_CACHE_DIR=/mnt/hdd/cache/uv`, `UV_LINK_MODE=copy`).
  Set them in your shell if they're not already set.
- Remove the test containers you started, once their run is finished.

**Cost (live models and tracing)**
- Bedrock (region `eu-north-1`, model IDs in config): use live calls only when a
  milestone needs them, always with a per-run spend cap. Before any run expected to cost
  more than about $2, run a small subset first, log the projected full cost in
  `PROGRESS.md`, and proceed if it fits the milestone's budget. Above $10 for one run, it
  becomes `NEEDS HUMAN`.
- Langfuse Cloud (EU, Hobby plan): evaluation runs trace with sampling (default 10%) or
  with tracing off. Log the expected trace volume before big runs.

**Reporting**
- Don't send progress chatter. Report only when (a) a milestone is `DONE`, (b) everything
  remaining is blocked on the human, or (c) the session is ending.
- Use this format:
  ```
  Done: <milestones/parts finished, with commit hashes>
  Verified: <test/eval commands and results>
  Decisions: <choices made without asking>
  Needs human: <numbered list with exact steps, or "none">
  Next: <what the next session starts with>
  ```

## CI on main

After every push to `main`, check GitHub Actions (`gh run list --branch main`, `gh pr checks`) and wait for the
runs to finish. A milestone or release is not done, and must not be tagged or reported as done, while CI on `main`
is red. Fix the cause (or, if a runner genuinely cannot run a job, make that workflow manual-only and document why
in `docs/operations.md`), then confirm the new run is green.

## Commands

- Setup: `make setup`
- Unit tests: `make test-unit`
- Full Python suite: set `COMMERCE_TEST_DATABASE_URL` to an isolated test database, then `make test`
  (in tmux, serially; see the operating rules above).
- Python lint, format, type checking and frontend build: `make lint`
- New machine: `make setup`, then `npx --prefix frontend playwright install chromium`. On macOS, `.python-version`
  may name a patch release your uv cannot fetch; export `UV_PYTHON=/opt/homebrew/bin/python3.12` (or another 3.12)
  in every shell and tmux command instead of editing the pin. Scripts must run on macOS bash 3.2.
- Copilot visual and layout checks (mocked API, no paid calls): `npm --prefix frontend run test:copilot`. Screenshots go through `copilot-tests/stable-shot.ts`: the element is compared at its baseline's size and is snapped to whole pixels, a height within 3 px of the baseline passes, a larger change fails with both sizes in the message. The
  screenshot baselines are Linux ones: refresh them only in the official image, never on macOS, with
  `docker run --rm --ipc=host -v "$PWD/frontend":/src:ro -v /tmp/out:/out mcr.microsoft.com/playwright:v<version of @playwright/test>-noble`
  (copy `frontend` to a scratch directory, `npm ci`, `vite build`, `playwright test --config playwright.copilot.config.ts --update-snapshots`).
- Copilot demo story against a seeded stack: `.venv/bin/python -B scripts/copilot_browser.py` with a
  disposable `COMMERCE_TEST_DATABASE_URL` (`--recording` for the demo seed). Release gate with live Bedrock:
  `COMMERCE_LIVE_BEDROCK=1 .venv/bin/python -B scripts/copilot_browser.py --live-bedrock` (spend cap $1).
  Check Langfuse afterwards with `scripts/verify_langfuse_traces.py <from-time> --expect-turns N`.
  The `--live-bedrock` gate first builds the app image fresh and checks it can read its runtime config
  (`scripts/verify_image_runtime.py`, also a CI step). Every file the app reads from `config/` must be listed in
  `decisionops/runtime_config.py` and copied by `deploy/local/Dockerfile.app`; a test keeps these in step.
- Agent stories (M17-D), no paid calls: `.venv/bin/python -B scripts/agent_stories.py` (an MCP client with a
  delegated key, a browser approval, a separate confirmation, then a signed helpdesk and a webhook receiver) on a
  disposable `COMMERCE_TEST_DATABASE_URL`; `--no-browser` approves with two HTTP requests. The live gate above also runs
  it with `--live-bedrock`. Try the same story from Claude Desktop with `docs/integration.md#try-the-agent-story-from-an-mcp-client-claude-code-or-claude-desktop`.
- Memory of the production stack (public rehearsal with every service, the reranker, photos and a burst of eight
  visitors): `DECISIONOPS_PUBLIC_REHEARSAL_HOOK=$PWD/deploy/production/memory-load.sh` with the rehearsal command in
  `docs/operations.md`, then `python3 scripts/memory_report.py results/scale/m17i-memory`. Re-run it after a change that makes
  a service heavier and update the limits in `deploy/production/compose.prod.yaml` (`tests/test_memory_limits.py` checks them).
- Regenerate the portfolio results: `make report`.
- Smoke the decision logic before running larger evaluation suites: `make eval`
- Regenerate the architecture diagram: `.venv/bin/python scripts/export_workflow_diagram.py`.
- Browser journeys: `.venv/bin/python -B scripts/customer_browser.py --compact` (the customer site, with the
  staff steps done in the Copilot) and the Copilot story below.
- Infrastructure: `make infra-plan`. Apply and destroy are operator-run only. See `docs/operations.md` for the local Compose release rehearsal.
- Demo: `make demo`. Remove the selected local fictional database with `make demo-reset`. Use `COMMERCE_DEMO_MODE=bedrock make demo-scenarios` for the live recording setup.

## Invariants (never break these)

- Models choose; they never act. No model, router, assistant, agent framework or MCP
  client may approve, create, execute, escalate, start an investigation or send a
  model-written message to a customer on its own. Add a test whenever you add a new entry
  point.
  The one exception is a delegated agent key (M17): a per-store API key that a manager
  issues and can revoke, with the separate "investigate" scope enabled by a manager, may
  start investigations and prepare batches through the agent MCP server, audited as
  `actor = mcp:<key id>`. Keys are read-only by default, have a daily cap on investigations
  (beyond it requests wait for a person) and a per-minute rate limit, and can never
  approve, confirm, execute, escalate or send, so no tool of that kind may exist (a test
  tries every such name). Webhook auto-investigation (M17-B) is a per-store setting, off by
  default, switched on only by a manager.
- Only two things may act:
  1. an authenticated human, through an explicit action;
  2. the deterministic approval policy (milestone M5d). It is versioned Python/config
     written by people and switched off / shadow / on only by an authenticated manager.
     The one exception is a brake (M15b-2): when a daily cap, the hourly rate limit (or three times the
     7-day hourly average) or the staff-undo threshold is reached, the system may lower it from On to Shadow, recorded as an immutable policy
     version with `actor = system:brake:<reason>`, an audit event and a notice to the approver.
     The system never raises it, and never saves any other setting; only a manager switches
     it back On.
     It auto-approves only when all conditions are met and the case is within its limits.
     It never treats model-read evidence as the sole basis (each required condition must come from a
     database read of a system of record, else the case goes to a person as "needs human: model-read
     evidence"), and never handles conflicts. Every reason it leaves a case to a person has one fixed plain
     sentence (`domain/policy_reasons.py`) shown on the card and said by the Copilot.
     It records `actor = policy:<version>`, binds to the exact proposal like a human
     would, and keeps an undo window.
  The scheduled sweep (M5e) may open cases and send customers **fixed templates** about
  facts the system recorded (for example "We noticed a problem with your parcel").
  Free-text, model-drafted messages always need a human to send them.
- Model outputs that read unstructured evidence (customer messages, carrier notes,
  photos) are stored as labelled "model-read" findings with a confidence. They inform
  people and the conditions, but low confidence always routes to a person.
- Tools exposed to models are read-only, except the two delegated start tools above
  (`investigate_case`, `prepare_batch`). Tool results quote text written by a customer or
  read from a photo or carrier note as untrusted content (`trust: untrusted_customer_text`),
  so a calling assistant is not steered by it. Approval links never approve on opening:
  they show a page, and an authenticated approver decides with a one-time token.
- Approval binds to the exact proposal (hash/generation); creation is a separate
  confirmation. Never merge them, including in batch flows. When the approval policy acts
  (M5d), it records both steps separately under `actor = policy:<version>`, inside the
  undo window.
- Customer-facing text never contains staff notes, policy internals, tool names or raw ids.
- The Copilot's model may phrase a reply but never supplies a fact (M19-A). It sees only a fact sheet built by code from
  this turn's tool results (customer-written text left out), and `chat/grounding.verify` rejects any reply that names an
  order, case, amount, currency, date, count, condition, status or policy clause that is not in that sheet; a rejected,
  failed or slow reply is replaced by the fixed wording and the rejection is shown in the activity panel. Refusals run
  before any model, and the reply step has no tool.
- Never fabricate results. Every number in docs, README, UI or CV text is produced by a
  script from saved run outputs. Never hand-edit a results table.
- Tests never call paid or remote model APIs. Use fakes and local doubles. Live-model runs
  are separate scripts gated by environment variables.
- Hand-labelled data (currently `data/commerce/adaptive-evaluation-v1/`) is never deleted;
  migrate it.
- Never commit secrets. Read keys only from environment variables.
- Keep the demo store fictional ("Maison Paris", "Demo store").
- Deleting code: only after proving it is unreachable from the running app (entry points
  in `compose.yaml` and `deploy/`), and after the `archive/pre-cleanup` tag exists.

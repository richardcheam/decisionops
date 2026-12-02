# Working agreement for coding agents

This repository is DecisionOps: an evidence-first, human-in-the-loop multi-agent system
for e-commerce delivery exceptions. Backend: FastAPI + PostgreSQL + LangGraph. Frontend:
React/TypeScript. Observability and evaluation: Langfuse (after milestone M3).

The active roadmap is `docs/plan/PORTFOLIO_ROADMAP.md`. Work through it autonomously,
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

## Commands

- Setup: `make setup`
- Unit tests: `make test-unit`
- Full Python suite: set `COMMERCE_TEST_DATABASE_URL` to an isolated test database, then `make test`.
- Python lint, format, type checking and frontend build: `make lint`
- Smoke the decision logic before running larger evaluation suites: `make eval`
- Regenerate the architecture diagram: `.venv/bin/python scripts/export_workflow_diagram.py`.
- Browser journeys: `.venv/bin/python -B scripts/commerce_customer_browser.py --compact` and
  `.venv/bin/python -B scripts/commerce_delivery_browser.py`.
- Demo: `make demo`. Remove the selected local fictional database with `make demo-reset`.

## Invariants (never break these)

- Models choose; they never act. No model, router, assistant, agent framework or MCP
  client may approve, create, execute, escalate, start an investigation or message a
  customer on its own. Those happen only through an explicit, authenticated human action.
  Add a test whenever you add a new entry point.
- Tools exposed to models are read-only.
- Approval binds to the exact proposal (hash/generation); creation is a separate
  confirmation. Never merge them, including in batch flows.
- Customer-facing text never contains staff notes, policy internals, tool names or raw ids.
- Never fabricate results. Every number in docs, README, UI or CV text is produced by a
  script from saved run outputs. Never hand-edit a results table.
- Tests never call paid or remote model APIs. Use fakes and local doubles. Live-model runs
  are separate scripts gated by environment variables.
- Hand-labelled data (currently `data/commerce/adaptive-evaluation-v1/`) is never deleted;
  migrate it.
- Never commit secrets. Read keys only from environment variables.
- Keep the demo store fictional ("Maison Paris", "Demo store").
- Deleting code: only after proving it is unreachable from the running app (entry points
  in `compose.yaml` and `docker/`), and after the `archive/pre-cleanup` tag exists.

# Roadmap progress

| Milestone | Status (TODO / IN PROGRESS / DONE / BLOCKED / NEEDS HUMAN) | Branch | Notes |
|---|---|---|---|
| M0 Baseline and archive | DONE | roadmap/m0-baseline | Baseline recorded and archive tag verified on GitHub. |
| M1 Clean sweep and restructure | TODO |  | |
| M2 One LangGraph graph | TODO |  | |
| M3 Model layer and Langfuse | TODO |  | |
| M4 Fresh, time-safe demo data and reset | TODO |  | |
| M5 Close the product loop | TODO |  | |
| M6 Evaluation suite (τ-bench style, in Langfuse) | TODO |  | |
| M7 Cost-aware cascade | TODO |  | |
| M8 Calibrated intent routing | TODO |  | |
| M9 Grounded staff assistant | TODO |  | |
| M10 MCP server | TODO |  | |
| M11 Policy retrieval with citations | TODO |  | |
| M12 External benchmark (optional) | TODO |  | |
| M13 Packaging for reviewers | TODO |  | |

## Log

### M0 · 2026-12-01

- Changed: tracked the supplied roadmap and working agreement, and created this progress file.
- Commands run and results: `git ls-remote origin refs/heads/main refs/tags/archive/pre-cleanup` verified remote main at `36a9d4343ad2f5f1bba490f04a7b4501e7ebadd7` with no existing archive tag.
- Commands run and results: `git tag archive/pre-cleanup 36a9d4343ad2f5f1bba490f04a7b4501e7ebadd7`, `git push origin refs/tags/archive/pre-cleanup`, and `git ls-remote origin refs/tags/archive/pre-cleanup` created and verified the GitHub archive tag.
- Commands run and results: `uv sync --locked --only-group commerce`, `uv sync --locked --all-groups` in a separate environment, `npm --prefix frontend ci`, and `npm --prefix frontend run build` passed. `python3 -B -S scripts/commerce_ci_tests.py dependency-free` collected 527, passed 160, and skipped 367 opt-in tests. Isolated `bash scripts/demo.sh start` and `bash scripts/demo.sh health` returned ready in mock-specialist mode. No live model or paid API calls.
- Commands run and results: `.venv/bin/python -B scripts/commerce_ci_tests.py postgres` passed 294/294 with zero skips. Full discovery in the Commerce-only environment collected 527, with 476 passed, 49 skipped and two failures in the old mock Decisions continuation checks. Both browser suites passed (25 customer and 11 staff); both verified one replacement and reservation.
- Commands run and results: the opted-in comparison first failed while installing a checkpoint schema under concurrent tests. It passed 4/4 when rerun against independent PostgreSQL. The SDK suite first failed the two legacy CLI isolation checks on the random port. All 28 tests passed on the documented CI port and database. The simulated adapter command passed. Logs and first-failure tracebacks are under `/tmp/decisionops-roadmap-m0`.
- Decisions: measure the committed main first in a separate worktree. Preserve all 87 modified or untracked entries in the original checkout. Treat M1’s M14 reference as M13, the roadmap’s last milestone.
- Needs human: none identified yet.

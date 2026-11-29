# Commerce operating runbook

Use the [demo quickstart](../../README.md#run-the-demo) for Compose. It configures
the database, runs migrations and seeds the fictional shop. Use the
[deployment guide](../PORTFOLIO_DEPLOYMENT.md) for worker recovery and database
restore.

## Database connection

The Docker launcher configures the demo database. For host-side development or
tests, use a disposable PostgreSQL 16 database with a `postgresql+psycopg://` URL.
See [host development](#host-development) for the direct app commands.
The API’s `/health` endpoint checks readiness. If it fails after changing images,
check whether the app supports the installed schema before restarting workers.

An existing demo volume keeps its original fixture and saved work. Use the
[fictional demo reset](../ARCHIVE.md#reset-the-fictional-compose-demo) only when
you want to discard those records.

## Model-free regression checks

Install the locked Commerce dependencies, then point the tests at a disposable
loopback PostgreSQL database. The database test profile creates temporary
schemas and fails if a required test skips.

```bash
uv sync --locked --only-group commerce --only-group commerce-api
export COMMERCE_TEST_DATABASE_URL='postgresql+psycopg://USER@127.0.0.1:PORT/commerce_delivery_test'
python3 -B -S scripts/commerce_ci_tests.py dependency-free
.venv/bin/python -B scripts/commerce_ci_tests.py postgres
```

The older provider CLI tests require the exact PostgreSQL identity in the
[Commerce CI service](../../.github/workflows/commerce.yml), including loopback
port 55446 mapped to server port 5432. Use the [customer browser smoke test](../PORTFOLIO_DEMO.md#run-the-browser-smoke-test)
for browser verification and SQL counts on a fresh fixture.

## Offline operator configuration checks

The optional [Decisions operator kit](../../scripts/commerce_decisions_operator/README.md)
has a verifier for its [configuration](../../scripts/commerce_decisions_operator/api-decisions-proposed.json).
The [Nano configuration](../../data/commerce/api-nano-proposed.json) is an SDK
test fixture. Its tests use mocked HTTP and verify that supplying credentials and
a configuration alone cannot authorize a live request.

## Model-free evaluation

The [frozen eligibility regression](../../data/commerce/regression-v1.json) checks
policy decisions. The customer/staff comparison exercises the same cases with
the rules, simulated specialists, and a simulated model adapter. The delivery
comparison checks identical cases across investigation modes.

```bash
python3 -B -S -m decisionops.commerce.evaluation
.venv/bin/python -B -m decisionops.commerce.customer_evaluation --simulate-adapter
.venv/bin/python -B -m decisionops.commerce.comparison --postgres
```

These comparisons exercise the application and typed action interfaces. Live-model
quality and latency require separate measurements.

## Host development

Use a disposable PostgreSQL database. This example uses Docker for PostgreSQL and
runs Ollama and the app directly on your machine. Run it from the checkout.

```bash
docker run -d --name decisionops-local-model-db -p 127.0.0.1:55480:5432 \
  -e POSTGRES_DB=decisionops_demo -e POSTGRES_USER=demo \
  -e POSTGRES_PASSWORD=fictional-local-database postgres:16
docker exec decisionops-local-model-db pg_isready -U demo -d decisionops_demo
```

Repeat the readiness check until PostgreSQL accepts connections. In the app shell:

```bash
export COMMERCE_DATABASE_URL='postgresql+psycopg://demo:fictional-local-database@127.0.0.1:55480/decisionops_demo'
export COMMERCE_LLM_MODEL=qwen35-local:2b
export COMMERCE_STAFF_USERNAME=operator
export COMMERCE_STAFF_PASSWORD=fictional-manager-demo-only
export COMMERCE_CUSTOMER_CAMILLE_PASSWORD=fictional-camille-demo-only
export COMMERCE_CUSTOMER_ALEX_PASSWORD=fictional-alex-demo-only

uv sync --locked --only-group commerce
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/alembic upgrade head
.venv/bin/python -B -m decisionops.commerce.portfolio_seed
.venv/bin/python -B -m decisionops.commerce.worker setup
.venv/bin/python -B scripts/commerce_delivery_local.py --mode llm --port 8155
```

From another terminal, run `curl --fail http://127.0.0.1:8155/health`.
Staff can sign in as `operator`. Use `camille` for the customer view of Lyon.

The health response should say `local_llm`. Sign in at
[Customer](http://127.0.0.1:8155/customer) or [Staff](http://127.0.0.1:8155/staff).
Open Lyon and ask staff to investigate. Check that it proposes a replacement only
after the records support one. Then try Lille and Saint-Denis and check that
neither gets a replacement proposal. Creation still takes staff approval and a
separate confirmation.

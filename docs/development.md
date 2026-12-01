# Develop and verify DecisionOps

Use Docker Compose for the app. Copy `.env.example` to `.env` once if you need to
override the local defaults. See the [local model guide](LOCAL_MODEL.md) for
Ollama setup. Use synthetic data for every local check.

```bash
make demo
bash scripts/demo.sh health
bash scripts/demo.sh stop
```

The launcher prints the customer and staff URLs. It preserves the database when
stopped. Run `make demo-reset` only when you want to delete the selected
fictional demo project's database volume.

For development, use Python and Node versions in the repository and run
`make setup`. Set `COMMERCE_TEST_DATABASE_URL` to a disposable database before
running `make test`. The tests use fakes for model calls. Each PostgreSQL test
owns a separate schema and the browser runners build and use the real app.
`make test-unit` runs without PostgreSQL. `make lint` checks Python and TypeScript.

```bash
.venv/bin/python -B scripts/commerce_customer_browser.py --compact
.venv/bin/python -B scripts/commerce_delivery_browser.py
```

Set `COMMERCE_BROWSER_PATH` to a Chromium-compatible executable if you use a
locally installed browser. The runners check database readiness, migrations,
and the browser journey. If sign-in fails, compare the account configured in
`.env` with the one shown in the demo instructions. Check health before retrying.

[Previous releases and experiments](https://github.com/richardcheam/decisionops/tree/archive/pre-cleanup)

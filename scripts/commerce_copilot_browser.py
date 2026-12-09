"""Seed the demo story in a fresh schema, run the app and workers, then check /copilot.

Requires a disposable COMMERCE_TEST_DATABASE_URL, locked dependencies, Node 20+ and
frontend npm ci. Uses fictional data and the mock specialists, so no paid calls.
`--serve` keeps the app running for manual inspection instead of running Playwright.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url

    from decisionops.agents.graph import graph_schema, setup_checkpoints
    from decisionops.store.database import database_engine
    from decisionops.store.portfolio_seed import seed

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8158)
    parser.add_argument("--serve", action="store_true", help="keep serving until interrupted")
    parser.add_argument("--recording", action="store_true", help="add the recording cases")
    parser.add_argument("--skip-build", action="store_true")
    args = parser.parse_args()
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        parser.error("Set isolated COMMERCE_TEST_DATABASE_URL")
    schema = "copilot_browser_" + uuid.uuid4().hex
    admin = database_engine(url)
    scoped = make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    engine = database_engine(scoped)
    with admin.begin() as c:
        c.exec_driver_sql("CREATE SCHEMA " + schema)
    child = None
    try:
        config = Config(str(ROOT / "alembic.ini"))
        with engine.begin() as c:
            config.attributes["connection"] = c
            command.upgrade(config, "head")
        seed(engine, recording=args.recording)
        setup_checkpoints(engine)
        if not args.skip_build:
            subprocess.run(["npm", "--prefix", "frontend", "run", "build"], cwd=ROOT, check=True)
        env = dict(
            os.environ,
            COMMERCE_DATABASE_URL=scoped.render_as_string(hide_password=False),
            COMMERCE_STAFF_USERNAME="operator",
            COMMERCE_STAFF_PASSWORD="fictional-copilot-demo-only",
            COMMERCE_HELPER_PASSWORD="fictional-helper-demo-only",
            COMMERCE_WEB_URL=f"http://127.0.0.1:{args.port}",
            LANGSMITH_TRACING="false",
            LANGCHAIN_TRACING_V2="false",
        )
        (ROOT / "runs").mkdir(exist_ok=True)
        with open(ROOT / "runs/copilot-browser-server.log", "w") as output:
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "scripts/commerce_delivery_local.py",
                    "--port",
                    str(args.port),
                ],
                cwd=ROOT,
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
            for _ in range(200):
                if child.poll() is not None:
                    raise RuntimeError("Copilot app exited before readiness")
                try:
                    with urllib.request.urlopen(env["COMMERCE_WEB_URL"] + "/health", timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Copilot app readiness deadline")
            if args.serve:
                print(
                    json.dumps(
                        {"url": env["COMMERCE_WEB_URL"] + "/copilot", "username": "operator"}
                    ),
                    flush=True,
                )
                child.wait()
                return
            subprocess.run(
                ["npx", "playwright", "test", "--config", "playwright.copilot-story.config.ts"],
                cwd=ROOT / "frontend",
                env=env,
                check=True,
                timeout=300,
            )
            with engine.connect() as c:
                created, claims = c.exec_driver_sql(
                    "SELECT (SELECT count(*) FROM commerce_operations),"
                    " (SELECT count(*) FROM commerce_carrier_claims)"
                ).one()
            print(json.dumps({"browser": "passed", "operations": created, "claims": claims}))
    finally:
        if child:
            child.terminate()
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        engine.dispose()
        with admin.begin() as c:
            for name in (graph_schema(schema), schema):
                c.exec_driver_sql(
                    "DROP SCHEMA IF EXISTS "
                    + c.dialect.identifier_preparer.quote(name)
                    + " CASCADE"
                )
        admin.dispose()


if __name__ == "__main__":
    main()

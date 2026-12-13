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
    parser.add_argument(
        "--skip-agent-stories",
        action="store_true",
        help="with --live-bedrock, do not also run the MCP client and webhook stories (M17-D)",
    )
    parser.add_argument(
        "--live-bedrock",
        action="store_true",
        help="run the specialists on Bedrock (costs money; needs COMMERCE_LIVE_BEDROCK=1)",
    )
    args = parser.parse_args()
    if args.live_bedrock and os.environ.get("COMMERCE_LIVE_BEDROCK") != "1":
        parser.error("Live Bedrock costs money: set COMMERCE_LIVE_BEDROCK=1 to allow it")
    if args.live_bedrock:
        # The story runs the app from this checkout, where config/ always exists. A release gate
        # must also prove the built image can read what it needs, so it builds the image fresh.
        subprocess.run(
            [sys.executable, "-B", "scripts/verify_image_runtime.py"], cwd=ROOT, check=True
        )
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
    started_at = time.time()
    try:
        config = Config(str(ROOT / "alembic.ini"))
        if args.live_bedrock:
            # The spend ledger is in the public schema and holds the $1 daily local cap.
            with admin.begin() as c:
                config.attributes["connection"] = c
                command.upgrade(config, "head")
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
            COMMERCE_STORY_PHOTO_READS="1" if args.live_bedrock else "",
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
                    *(["--mode", "bedrock"] if args.live_bedrock else []),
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
                timeout=600,
            )
            with engine.connect() as c:
                created, claims = c.exec_driver_sql(
                    "SELECT (SELECT count(*) FROM commerce_operations),"
                    " (SELECT count(*) FROM commerce_carrier_claims)"
                ).one()
            result = {"browser": "passed", "operations": created, "claims": claims}
            if args.live_bedrock:
                result.update(live_check(engine, started_at))
            print(json.dumps(result))
            if args.live_bedrock and (result["fallback_decisions"] or not result["model_answers"]):
                raise SystemExit(
                    "Live gate failed: specialist decisions did not all come from Bedrock"
                )
            if args.live_bedrock and not args.skip_agent_stories:
                # The same gate also proves the agents from another host: an MCP client and a
                # webhook receiver, on their own fresh schema and ports.
                subprocess.run(
                    [sys.executable, "-B", "scripts/commerce_agent_stories.py", "--live-bedrock"],
                    cwd=ROOT,
                    env=dict(os.environ),
                    check=True,
                    timeout=900,
                )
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


def live_check(engine, started_at):
    """Every dispatched specialist decision must have a charged ledger row: no fallbacks."""
    from datetime import datetime, timezone

    import sqlalchemy as sa

    from decisionops.store import schema as db

    ledger = db.public_model_budget.to_metadata(sa.MetaData(), schema="public")
    with engine.connect() as c:
        dispatched = (
            c.execute(
                sa.select(db.specialist_calls.c.id).where(db.specialist_calls.c.dispatch_count > 0)
            )
            .scalars()
            .all()
        )
        charged = set(
            c.execute(
                sa.select(ledger.c.step).where(
                    ledger.c.step.in_(dispatched), ledger.c.charged_nanos.is_not(None)
                )
            ).scalars()
        )
        spent = c.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(ledger.c.charged_nanos), 0)).where(
                ledger.c.settled_at >= datetime.fromtimestamp(started_at, timezone.utc)
            )
        )
    return {
        "specialist_decisions": len(dispatched),
        "model_answers": len(charged),
        "fallback_decisions": len(dispatched) - len(charged),
        "spent_usd": f"{spent / 1_000_000_000:.6f}",
    }


if __name__ == "__main__":
    main()

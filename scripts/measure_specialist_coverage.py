"""Measure live specialist coverage on the demo seed: how many conditions each
investigation verifies, and how often a proposal appears, against a deterministic baseline.

Live Bedrock calls cost money. The run needs COMMERCE_LIVE_BEDROCK=1, an isolated
COMMERCE_TEST_DATABASE_URL, and stops before --cap-usd. Every call is also held by the
database spend ledger ($1 per day for local Bedrock), which fails closed.

Each (model, repeat, order) is one JSON line; --resume skips lines already written.
A decision that fell back to fixture specialists has no charged ledger row and is
counted as a fallback, never as model coverage.

    COMMERCE_LIVE_BEDROCK=1 COMMERCE_TEST_DATABASE_URL=... \\
      .venv/bin/python -B scripts/measure_specialist_coverage.py \\
      --models eu.amazon.nova-micro-v1:0 --repeats 5 --cap-usd 1 --out runs/coverage
"""

import argparse
import collections
import json
import os
import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

NANOS = 1_000_000_000
SPECIALIST_CONDITIONS = ("paid", "no_previous_compensation", "shipped", "loss_confirmed")


def migrate(engine):
    from alembic import command
    from alembic.config import Config

    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as c:
        config.attributes["connection"] = c
        command.upgrade(config, "head")


def fresh_schema(url, recording):
    from sqlalchemy.engine import make_url

    from decisionops.agents.graph import setup_checkpoints
    from decisionops.store.database import database_engine
    from decisionops.store.portfolio_seed import seed

    schema = "coverage_" + uuid.uuid4().hex[:16]
    with database_engine(url).begin() as c:
        c.exec_driver_sql("CREATE SCHEMA " + schema)
    scoped = make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    engine = database_engine(scoped)
    migrate(engine)
    seed(engine, recording=recording)
    setup_checkpoints(engine)
    return schema, scoped, engine


def drop_schema(url, schema):
    from decisionops.agents.graph import graph_schema
    from decisionops.store.database import database_engine

    with database_engine(url).begin() as c:
        for name in (graph_schema(schema), schema):
            c.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')


def cases(engine, store):
    """Every open delivery exception, in queue order: the cases the Copilot investigates."""
    import sqlalchemy as sa

    from decisionops.chat.copilot import INVESTIGABLE
    from decisionops.store import schema as db
    from decisionops.store.delivery import queue

    with engine.begin() as c:
        rows = queue(c, store)
        found = []
        for row in rows:
            case_id = row.get("case_id")
            if not case_id:
                continue
            status = c.scalar(sa.select(db.cases.c.status).where(db.cases.c.id == case_id))
            number = c.scalar(
                sa.select(db.orders.c.display_number).where(db.orders.c.id == row["order_id"])
            )
            if status in INVESTIGABLE:
                found.append((number.removeprefix("#"), case_id))
        return found


def investigate(engine, case_id, number, mode, model, timeout=180):
    import sqlalchemy as sa

    from decisionops.agents import runs as service
    from decisionops.agents.investigation_worker import enqueue, work_once
    from decisionops.domain.cases import lock_case

    with service.transaction(engine) as c:
        case = lock_case(c, case_id)
        run = enqueue(
            c,
            engine,
            case_id,
            f"Investigate {number}",
            "COVERAGE-" + uuid.uuid4().hex,
            case["generation"],
            mode,
            model=model,
            actor="coverage-measurement",
        )
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        work_once(engine)
        if service.inspect(engine, run["id"])["state"] != "active":
            break
    from decisionops.agents.investigation_worker import view
    from decisionops.store import schema as db

    with engine.begin() as c:
        result = view(c, case_id)
        proposal = c.scalar(sa.select(db.cases.c.proposal_id).where(db.cases.c.id == case_id))
    return run["id"], result, proposal is not None, round(time.monotonic() - started, 1)


def model_calls(engine, run_id):
    """Specialist decisions, reminders, and the ledger rows that prove a model answered."""
    import sqlalchemy as sa

    from decisionops.agents.specialists import calls
    from decisionops.store import schema as db

    ledger = db.public_model_budget.to_metadata(sa.MetaData(), schema="public")
    with engine.begin() as c:
        rows = calls(c, run_id)
        dispatched = [r for r in rows if r["dispatch_count"]]
        reminders = sum(
            "reminder"
            in ((r["request"] or {}).get("policy", {}).get("projection", {}).get("coverage") or {})
            for r in rows
        )
        charged = c.execute(
            sa.select(ledger.c.step, ledger.c.charged_nanos).where(ledger.c.run_id == run_id)
        ).all()
    steps = {step for step, nanos in charged if nanos is not None}
    return {
        "decisions": len(dispatched),
        "model_answers": sum(r["id"] in steps for r in dispatched),
        "fallbacks": sum(r["id"] not in steps for r in dispatched),
        "reminders": reminders,
        "cost_nanos": sum(nanos or 0 for _, nanos in charged),
        "unsettled_calls": sum(nanos is None for _, nanos in charged),
    }


def spent_since(engine, start):
    import sqlalchemy as sa

    from decisionops.store import schema as db

    ledger = db.public_model_budget.to_metadata(sa.MetaData(), schema="public")
    with engine.begin() as c:
        return c.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(ledger.c.charged_nanos), 0)).where(
                ledger.c.settled_at >= start
            )
        )


def summarise(items, baseline):
    by_model = {}
    for item in items:
        by_model.setdefault(item["model"], []).append(item)
    summary = {}
    for model, rows in by_model.items():
        expected = sum(len(baseline[r["order"]]["verified"]) for r in rows)
        covered = sum(len(set(r["verified"]) & set(baseline[r["order"]]["verified"])) for r in rows)
        proposable = [r for r in rows if baseline[r["order"]]["proposal"]]
        decisions = sum(r["decisions"] for r in rows)
        # Conditions the specialists themselves read. Stock and policy are read by the
        # deterministic join, which skips stock when no replacement is possible.
        owned = set(SPECIALIST_CONDITIONS)
        owned_expected = sum(len(owned & set(baseline[r["order"]]["verified"])) for r in rows)
        owned_covered = sum(
            len(owned & set(r["verified"]) & set(baseline[r["order"]]["verified"])) for r in rows
        )
        summary[model] = {
            "runs": len(rows),
            "condition_coverage": round(covered / expected, 4) if expected else None,
            "specialist_condition_coverage": round(owned_covered / owned_expected, 4)
            if owned_expected
            else None,
            "missed_conditions": dict(
                sorted(
                    collections.Counter(
                        name
                        for r in rows
                        for name in set(baseline[r["order"]]["verified"]) - set(r["verified"])
                    ).items()
                )
            ),
            "proposal_rate_where_baseline_proposes": round(
                sum(r["proposal"] for r in proposable) / len(proposable), 4
            )
            if proposable
            else None,
            "runs_with_baseline_proposal": len(proposable),
            "runs_needing_reminder": sum(r["reminders"] > 0 for r in rows),
            "decisions": decisions,
            "fallback_decisions": sum(r["fallbacks"] for r in rows),
            "cost_usd": str(Decimal(sum(r["cost_nanos"] for r in rows)) / NANOS),
            "mean_seconds": round(sum(r["seconds"] for r in rows) / len(rows), 1),
        }
        covered_cost = Decimal(sum(r["cost_nanos"] for r in rows)) / NANOS
        summary[model]["cost_per_run_usd"] = str(round(covered_cost / len(rows), 6))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", required=True, help="comma-separated Bedrock model ids")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--cap-usd", type=Decimal, default=Decimal("1"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--recording", action="store_true")
    parser.add_argument("--limit", type=int, help="only the first N cases (smoke)")
    args = parser.parse_args()
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if os.environ.get("COMMERCE_LIVE_BEDROCK") != "1" or not url:
        parser.error("Set COMMERCE_LIVE_BEDROCK=1 and an isolated COMMERCE_TEST_DATABASE_URL")
    if not Decimal("0") < args.cap_usd <= Decimal("1"):
        parser.error("The cap must be above $0 and at most $1")

    from datetime import datetime, timezone

    from decisionops.llm import public_bedrock
    from decisionops.store.database import database_engine

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    allowed = set(public_bedrock.catalog()["selection"]["cascade_small_candidates"])
    if not set(models) <= allowed:
        parser.error(f"Models must be priced specialist candidates: {sorted(allowed)}")
    args.out.mkdir(parents=True, exist_ok=True)
    items_path = args.out / "items.jsonl"
    done = set()
    items = []
    if args.resume and items_path.exists():
        for line in items_path.read_text().splitlines():
            item = json.loads(line)
            items.append(item)
            done.add((item["model"], item["repeat"], item["order"]))
    elif items_path.exists():
        parser.error(f"{items_path} exists; pass --resume or choose another --out")

    store = os.environ.setdefault("COMMERCE_STORE_ID", "demo-store")
    # The spend ledger lives in this database's public schema and enforces the daily cap.
    migrate(database_engine(url))
    started_at = datetime.now(timezone.utc)

    # Deterministic baseline: what the records allow every investigation to verify.
    baseline_path = args.out / "baseline.json"
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text())
    else:
        schema, _, engine = fresh_schema(url, args.recording)
        try:
            baseline = {}
            for number, case_id in cases(engine, store)[: args.limit]:
                _, result, proposal, _ = investigate(engine, case_id, number, "rules", None)
                facts = (result or {}).get("facts", {})
                baseline[number] = {
                    "verified": sorted(k for k, v in facts.items() if v is not None),
                    "proposal": proposal,
                }
        finally:
            drop_schema(url, schema)
        baseline_path.write_text(json.dumps(baseline, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"baseline_cases": len(baseline)}), flush=True)

    cap = int(args.cap_usd * NANOS)
    with items_path.open("a") as out:
        for model in models:
            # Specialists use the catalogue's small model; select the candidate in-process.
            public_bedrock.catalog()["selection"]["default_small"] = model
            os.environ["COMMERCE_STAFF_INVESTIGATION_MODE"] = "bedrock"
            for repeat in range(1, args.repeats + 1):
                todo = [n for n in baseline if (model, repeat, n) not in done]
                if not todo:
                    continue
                schema, scoped, engine = fresh_schema(url, args.recording)
                os.environ["COMMERCE_DATABASE_URL"] = scoped.render_as_string(hide_password=False)
                try:
                    for number, case_id in cases(engine, store):
                        if number not in todo:
                            continue
                        if spent_since(engine, started_at) >= cap * 0.9:
                            print(json.dumps({"stopped": "cap", "model": model}), flush=True)
                            return summary_out(args, items, baseline)
                        run_id, result, proposal, seconds = investigate(
                            engine, case_id, number, "llm", model
                        )
                        facts = (result or {}).get("facts", {})
                        item = {
                            "model": model,
                            "repeat": repeat,
                            "order": number,
                            "verified": sorted(k for k, v in facts.items() if v is not None),
                            "proposal": proposal,
                            "state": (result or {}).get("state"),
                            "seconds": seconds,
                            **model_calls(engine, run_id),
                        }
                        out.write(json.dumps(item, sort_keys=True) + "\n")
                        out.flush()
                        items.append(item)
                        print(
                            json.dumps(
                                {
                                    k: item[k]
                                    for k in (
                                        "model",
                                        "repeat",
                                        "order",
                                        "proposal",
                                        "decisions",
                                        "fallbacks",
                                        "reminders",
                                    )
                                }
                            ),
                            flush=True,
                        )
                finally:
                    drop_schema(url, schema)
    return summary_out(args, items, baseline)


def summary_out(args, items, baseline):
    summary = summarise(items, baseline)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

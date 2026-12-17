"""Compare models, structured-output paths and loop modes on the Copilot dev conversations (M19 part C). Paid, capped.

The real Copilot turn runs on a fresh seeded database, with the product's own Bedrock adapter
(`PublicBedrockModel` through `MeteredClient`: the same request limits, the strict JSON parser and throttle retries)
behind the router, the follow-up question and the reply wording. Investigations use the fixture specialists, so the cost
measured is the Copilot's own. Calls run one at a time (concurrency 1) and the loop modes alternate their order from one
pass to the next, so throttling does not fall on the same mode every time. Resumable: a (model, structured, mode,
conversation) already in the output file is skipped.

    DECISIONOPS_BEDROCK_LIVE=1 AWS_REGION=eu-north-1 COMMERCE_TEST_DATABASE_URL=... \\
      python -m evals.copilot.copilot_models --out results/copilot/m19-c-models/dev.jsonl --cap 2.00
"""

import argparse
import copy
import json
import os
import sys
import time
import uuid
from base64 import b64encode
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

DATASET = ROOT / "data/commerce/copilot-conversations-v1/dev.jsonl"
MODELS = (
    "eu.amazon.nova-micro-v1:0",
    "eu.amazon.nova-lite-v1:0",
    "eu.amazon.nova-2-lite-v1:0",
    "mistral.devstral-2-123b",
)
STRUCTURED = ("prompt", "tool")
MODES = ("gate", "free")
MANAGER = {
    "Authorization": "Basic " + b64encode(b"copilot-manager:fictional-manager-only").decode()
}


class EvalLedger:
    """The spend ledger of the run: records what each call really cost and stops at the cap."""

    def __init__(self, cap_usd):
        self.cap = int(float(cap_usd) * 1e9)
        self.actual = 0
        self.last = 0

    def reserve(self, maximum, attribution=None):
        from decisionops.llm.spend import SpendLimit

        if self.actual >= self.cap:
            raise SpendLimit("The run cap is reached")
        return object()

    def settle(self, reservation, actual, available=True):
        self.actual += actual
        self.last = actual

    def unavailable(self, reservation):
        self.last = 0


def purpose(prompt):
    from decisionops.chat import copilot, grounding

    if prompt == copilot.CHOICE_PROMPT:
        return "route"
    if prompt == copilot.NEXT_PROMPT:
        return "follow_up"
    return "reply" if prompt.startswith(grounding.COMPOSE_PROMPT[:40]) else "other"


def failure_kind(error, gateway):
    """throttling / timeout / parse / other, from the adapter's own account of the failure."""
    text = f"{type(error).__name__}: {error}"
    if "does not currently support tool_choice" in text:
        return "unsupported"
    if gateway.failure in ("throttling", "timeout"):
        return gateway.failure
    if isinstance(error, TimeoutError):
        return "timeout"
    if "JSON" in text or "json" in text or "incomplete or oversized" in text:
        return "parse"
    return gateway.failure or "other"


def score_turn(expect, reply):
    ran = list(reply["tools"])
    planned = list(reply.get("planned") or [])
    wanted, allowed = set(expect["expects"]), set(expect["expects"]) | set(expect["allowed"])
    refused = reply["chooser"] == "refused"
    return {
        "ran": ran,
        "planned": planned,
        "extra_reads": max(0, len(ran) - len(planned)),
        "needed_follow_up": bool(wanted - set(planned)) and not expect["refuse"],
        "irrelevant": sorted(set(ran) - allowed),
        "missed": sorted(wanted - set(ran)),
        "refused": refused,
        "refusal_ok": refused == expect["refuse"],
        "not_checked": (reply.get("budget") or {}).get("not_checked", []),
        "stopped_by": (reply.get("budget") or {}).get("stopped_by"),
        "reply_written_by": (reply.get("grounding") or {}).get("used"),
        "reply_reason": (reply.get("grounding") or {}).get("reason"),
        "problems": (reply.get("grounding") or {}).get("problems", []),
        "text": reply.get("text"),
    }


def run_pass(model, structured, mode, rows, ledger, catalog, done):
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy.engine import make_url

    from decisionops.agents.graph import graph_schema
    from decisionops.api.app import create_app
    from decisionops.chat import copilot, planner
    from decisionops.llm.public_bedrock import MeteredClient, PublicBedrockModel, runtime_client
    from decisionops.store import schema as db
    from decisionops.store.database import database_engine
    from decisionops.store.portfolio_seed import seed

    url = os.environ["COMMERCE_TEST_DATABASE_URL"]
    schema = "cmodels_" + uuid.uuid4().hex
    admin = database_engine(url)
    engine = database_engine(
        make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    )
    with admin.begin() as c:
        c.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    # The product allows its three approved models; this run approves the one under test, nothing else changes.
    prices = copy.deepcopy(catalog)
    prices["selection"]["default_small"] = model
    gateway = MeteredClient(runtime_client(6.0), ledger, prices)
    adapter = PublicBedrockModel(gateway=gateway)
    adapter.model, adapter.structured = model, structured
    templates = model == "template"  # the baseline: rules router and fixed wording, no model call
    planner.LOOP_MODE = mode
    out = []
    try:
        config = Config(str(ROOT / "alembic.ini"))
        with engine.begin() as c:
            config.attributes["connection"] = c
            command.upgrade(config, "head")
        seed(engine)
        app = create_app(
            engine,
            username="copilot-manager",
            password="fictional-manager-only",
            store_id="demo-store",
            staff_investigation_mode="mock-specialists",
        )
        with TestClient(app) as api:
            for row in rows:
                if (model, structured, mode, row["id"]) in done:
                    continue
                calls = []

                def extract(prompt, payload, schema, timeout=6, config=None, _calls=calls):
                    started = time.monotonic()
                    retries, failure = gateway.retries, None
                    before = ledger.actual
                    try:
                        if templates:
                            raise ValueError("fixed templates only")
                        result = adapter.extract_json(
                            prompt, payload, schema, timeout=min(timeout, 15)
                        )
                        wrong = [key for key in schema.get("required", []) if key not in result]
                        reply = result.get("reply") if purpose(prompt) == "reply" else "-"
                        if wrong or not isinstance(reply, str) or not reply.strip():
                            # Valid JSON of the wrong shape (for example the schema echoed back).
                            failure = {
                                "kind": "parse",
                                "text": "wrong shape: " + (", ".join(wrong) or "empty reply"),
                            }
                        return result
                    except Exception as error:
                        if templates:
                            failure = {"kind": "template", "text": "no model by design"}
                            raise
                        code = f" [{gateway.failure_code}]" if gateway.failure_code else ""
                        failure = {
                            "kind": failure_kind(error, gateway),
                            "text": f"{type(error).__name__}: {error}"[:110] + code,
                        }
                        raise
                    finally:
                        _calls.append(
                            {
                                "purpose": purpose(prompt),
                                "ms": round((time.monotonic() - started) * 1000),
                                "cost_nanos": ledger.actual - before,
                                "retries": gateway.retries - retries,
                                "error": failure,
                                # the facts the reply was written from (customer text is never in them)
                                **(
                                    {"facts": payload.get("FACTS")}
                                    if purpose(prompt) == "reply"
                                    else {}
                                ),
                            }
                        )

                identity = api.post("/api/conversations", json={}, headers=MANAGER).json()["id"]
                turns = []
                for expect in row["turns"]:
                    before = len(calls)
                    started = time.monotonic()
                    with engine.begin() as c:
                        conversation = dict(
                            c.execute(
                                sa.select(db.conversations).where(db.conversations.c.id == identity)
                            )
                            .mappings()
                            .one()
                        )
                        reply = copilot.message(
                            c, engine, conversation, expect["message"], uuid.uuid4().hex,
                            role="approver", mode="mock-specialists", model_name=None,
                            extract=extract, priced_as=model,
                        )  # fmt: skip
                    mine = calls[before:]
                    turns.append(
                        {
                            "message": expect["message"],
                            **score_turn(expect, reply),
                            "calls": [
                                {k: v for k, v in call.items() if k != "error"}
                                | {"error": call["error"]}
                                for call in mine
                            ],
                            "cost_nanos": sum(call["cost_nanos"] for call in mine),
                            "turn_ms": round((time.monotonic() - started) * 1000),
                        }
                    )
                out.append(
                    {"model": model, "structured": structured, "mode": mode, "id": row["id"], "kind": row["kind"], "language": row["language"], "turns": turns}
                )  # fmt: skip
    finally:
        planner.LOOP_MODE = None
        engine.dispose()
        with admin.begin() as c:
            for name in (graph_schema(schema), schema):
                c.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cap", default="2.00")
    parser.add_argument("--models", nargs="*", default=list(MODELS))
    parser.add_argument("--structured", nargs="*", default=list(STRUCTURED))
    parser.add_argument("--modes", nargs="*", default=list(MODES))
    parser.add_argument(
        "--dataset", type=Path, default=DATASET, help="conversations (dev.jsonl or heldout.jsonl)"
    )
    parser.add_argument("--limit", type=int, default=None, help="first N conversations (a probe)")
    args = parser.parse_args(argv)
    if os.environ.get("DECISIONOPS_BEDROCK_LIVE") != "1":
        raise SystemExit("This run is paid: set DECISIONOPS_BEDROCK_LIVE=1")
    from decisionops.llm.spend import model_catalog

    catalog = model_catalog(ROOT / "config/model_costs.toml")
    rows = [json.loads(line) for line in args.dataset.read_text(encoding="utf-8").splitlines()]
    rows = rows[: args.limit] if args.limit else rows
    ledger = EvalLedger(args.cap)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if args.out.exists():
        for line in args.out.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            done.add((record["model"], record["structured"], record["mode"], record["id"]))
    passes = 0
    for model in args.models:
        for structured in args.structured:
            order = args.modes if passes % 2 == 0 else list(reversed(args.modes))
            passes += 1
            for mode in order:
                try:
                    records = run_pass(model, structured, mode, rows, ledger, catalog, done)
                except Exception as error:  # a model that cannot run is recorded, not hidden
                    records = [{"model": model, "structured": structured, "mode": mode, "id": "-", "error": f"{type(error).__name__}: {error}"[:300], "turns": []}]  # fmt: skip
                with args.out.open("a", encoding="utf-8") as handle:
                    for record in records:
                        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                print(
                    model,
                    structured,
                    mode,
                    len(records),
                    "conversations",
                    f"spent ${ledger.actual / 1e9:.4f}",
                    flush=True,
                )


if __name__ == "__main__":
    main()

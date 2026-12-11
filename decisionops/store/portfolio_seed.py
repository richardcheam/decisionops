"""Seed the default sweep demo and preserve any existing delivery fixture."""

from contextlib import ExitStack
import argparse
from datetime import datetime
import json
import os

from decisionops.store import recording_seed
from decisionops.store.customer_seed import seed as seed_customers, seed_sweep_threads
from decisionops.store.database import database_engine
from decisionops.store.delivery import report
from decisionops.store.delivery_seed import (
    COMPACT_ORDERS_BY_VERSION,
    COMPACT_SEED_ID,
    SWEEP_SEED_ID,
    STORE_ID,
    seed as seed_deliveries,
)


def seed(
    engine, now=None, *, compact=False, recording=False, connection=None, policy_embedder=None
):
    if recording and compact:
        raise ValueError("The recording profile requires the sweep demo")
    with ExitStack() as context:
        c = connection
        if c is None:
            c = context.enter_context(
                engine.connect().execution_options(isolation_level="READ COMMITTED")
            )
            context.enter_context(c.begin())
        result = seed_deliveries(engine, now, compact=compact, sweep=not compact, connection=c)
        version = result["seed_version"]
        already_recording = recording_seed.seeded(c) is not None
        if recording and result["event"] != "seeded" and not already_recording:
            raise ValueError("Use a fresh isolated database for the recording profile")
        seed_customers(
            engine,
            order_ids=COMPACT_ORDERS_BY_VERSION.get(version),
            distinct_conflict_owner=version == COMPACT_SEED_ID,
            sweep=version == SWEEP_SEED_ID,
            connection=c,
        )
        if version == SWEEP_SEED_ID:
            seed_sweep_threads(
                c,
                skip_orders=(recording_seed.MANUAL_ORDER,)
                if recording or already_recording
                else (),
            )
        if recording and not already_recording:
            seeded_at = datetime.fromisoformat(result["clock"])
            recording_seed.seed_cases(c, seeded_at)
            summary = report(c, STORE_ID, seeded_at)
            for field in ("completed", "open", "overdue", "exceptions"):
                result[field] = summary[field]
        if version == SWEEP_SEED_ID and not (recording or already_recording):
            from decisionops.domain.cases import clock as database_clock

            recording_seed.seed_photos(
                c,
                datetime.fromisoformat(result["clock"]) if "clock" in result else database_clock(c),
            )
        if recording or already_recording:
            result["recording_seed_version"] = recording_seed.SEED_ID
        from decisionops.store.policy_search import index_policy_clauses, load_policy_clauses

        from decisionops.domain.policy_binding import DEMO_POLICY

        # The research corpus includes counterfactual editions. Only activate
        # the policy edition represented by the demo's deterministic policy row.
        demo_clauses = [
            clause
            for clause in load_policy_clauses()
            if clause.store_id == DEMO_POLICY["store_id"]
            and clause.version == DEMO_POLICY["version"]
        ]
        index_policy_clauses(c, demo_clauses, embedder=policy_embedder)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resolution-cases", action="store_true")
    parser.add_argument("--judgement-demo", action="store_true")
    parser.add_argument(
        "--policy-embeddings",
        action="store_true",
        help="Index both policy vector variants with the configured provider",
    )
    args = parser.parse_args()
    recording = os.environ.get("COMMERCE_DEMO_RECORDING") == "1"
    if recording and (args.resolution_cases or args.judgement_demo):
        parser.error("The recording profile already prepares its own resolution case")
    embedder = None
    if args.policy_embeddings:
        from decisionops.llm.policy_models import PolicyModelSettings

        embedder = PolicyModelSettings.from_env().embedder()
    engine = database_engine()
    try:
        with (
            engine.connect().execution_options(isolation_level="READ COMMITTED") as connection,
            connection.begin(),
        ):
            result = seed(
                engine, recording=recording, connection=connection, policy_embedder=embedder
            )
            if args.resolution_cases:
                from decisionops.store.resolution_seed import seed_resolution_cases

                result["resolution_cases"] = seed_resolution_cases(connection)
            if args.judgement_demo:
                from decisionops.store.judgement_seed import seed_judgement_cases

                result["judgement_cases"] = seed_judgement_cases(connection)
        print(json.dumps(result))
    finally:
        engine.dispose()

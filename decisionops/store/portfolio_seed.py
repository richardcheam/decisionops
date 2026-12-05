"""Seed the default sweep demo and preserve any existing delivery fixture."""

from contextlib import ExitStack
import argparse
import json

from decisionops.store.customer_seed import seed as seed_customers, seed_sweep_threads
from decisionops.store.database import database_engine
from decisionops.store.delivery_seed import (
    COMPACT_ORDERS_BY_VERSION,
    COMPACT_SEED_ID,
    SWEEP_SEED_ID,
    seed as seed_deliveries,
)


def seed(engine, now=None, *, compact=False, connection=None):
    with ExitStack() as context:
        c = connection
        if c is None:
            c = context.enter_context(
                engine.connect().execution_options(isolation_level="READ COMMITTED")
            )
            context.enter_context(c.begin())
        result = seed_deliveries(engine, now, compact=compact, sweep=not compact, connection=c)
        version = result["seed_version"]
        seed_customers(
            engine,
            order_ids=COMPACT_ORDERS_BY_VERSION.get(version),
            distinct_conflict_owner=version == COMPACT_SEED_ID,
            sweep=version == SWEEP_SEED_ID,
            connection=c,
        )
        if version == SWEEP_SEED_ID:
            seed_sweep_threads(c)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resolution-cases", action="store_true")
    parser.add_argument("--judgement-demo", action="store_true")
    args = parser.parse_args()
    engine = database_engine()
    try:
        with engine.begin() as connection:
            result = seed(engine, connection=connection)
            if args.resolution_cases:
                from decisionops.store.resolution_seed import seed_resolution_cases

                result["resolution_cases"] = seed_resolution_cases(connection)
            if args.judgement_demo:
                from decisionops.store.judgement_seed import seed_judgement_cases

                result["judgement_cases"] = seed_judgement_cases(connection)
        print(json.dumps(result))
    finally:
        engine.dispose()

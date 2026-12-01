"""Seed the default sweep demo and preserve any existing delivery fixture."""

from contextlib import ExitStack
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
    engine = database_engine()
    try:
        print(json.dumps(seed(engine)))
    finally:
        engine.dispose()

"""Seed the three-case portfolio demo, preserving existing delivery fixtures."""

import json

from decisionops.store.customer_seed import seed as seed_customers
from decisionops.store.database import database_engine
from decisionops.store.delivery_seed import (
    COMPACT_ORDERS_BY_VERSION,
    COMPACT_SEED_ID,
    seed as seed_deliveries,
)


def seed(engine, now=None):
    result = seed_deliveries(engine, now, compact=True)
    order_ids = COMPACT_ORDERS_BY_VERSION.get(result["seed_version"])
    seed_customers(
        engine,
        order_ids=order_ids,
        distinct_conflict_owner=result["seed_version"] == COMPACT_SEED_ID,
    )
    return result


if __name__ == "__main__":
    engine = database_engine()
    try:
        print(json.dumps(seed(engine)))
    finally:
        engine.dispose()

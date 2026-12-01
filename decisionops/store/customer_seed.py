"""Fictional customers with different orders; no credentials in business data."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from decisionops.store import schema as db
from decisionops.store.database import database_engine

OWNERS = {
    "camille": ("Camille Martin", ("LYON", "SPLIT", "CONFLICT", "HISTORY", "ONTIME", "NONRECEIPT")),
    "alex": ("Alex Bernard", ("FLIGHT", "OVERDUE", "OUTAGE", "REPLACED", "SAINTDENIS")),
}


def seed(engine, *, order_ids=None, distinct_conflict_owner=False):
    owners = OWNERS
    if distinct_conflict_owner:
        name, orders = OWNERS["camille"]
        owners = {
            **OWNERS,
            "camille": (name, tuple(order for order in orders if order != "CONFLICT")),
            "chloe": ("Chloé Laurent", ("CONFLICT",)),
        }

    with engine.begin() as c:
        available = set(
            c.execute(
                sa.select(db.orders.c.id).where(db.orders.c.store_id == "demo-store")
            ).scalars()
        )
        for identity, (name, orders) in owners.items():
            c.execute(
                insert(db.customers)
                .values(id=identity, store_id="demo-store", display_name=name)
                .on_conflict_do_nothing()
            )
            for order in orders:
                if order_ids is not None and order not in order_ids:
                    continue
                actual = order if order in available else f"DEMO-{order}"
                if actual in available:
                    c.execute(
                        insert(db.customer_orders)
                        .values(customer_id=identity, store_id="demo-store", order_id=actual)
                        .on_conflict_do_nothing()
                    )


if __name__ == "__main__":
    engine = database_engine()
    try:
        seed(engine)
    finally:
        engine.dispose()

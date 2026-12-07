"""Fictional customers with different orders; no credentials in business data."""

from contextlib import nullcontext

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from decisionops.domain.cases import event, identifier
from decisionops.store import schema as db
from decisionops.store.database import database_engine
from decisionops.store.delivery_seed import (
    STORE_ID,
    SWEEP_CASES,
    SWEEP_REGULAR_ORDERS,
    SWEEP_SEED_ID,
)

OWNERS = {
    "camille": ("Camille Martin", ("LYON", "SPLIT", "CONFLICT", "HISTORY", "ONTIME", "NONRECEIPT")),
    "alex": ("Alex Bernard", ("FLIGHT", "OVERDUE", "OUTAGE", "REPLACED", "SAINTDENIS")),
}
SWEEP_NAMES = {
    "camille": "Camille Martin",
    "alex": "Alex Bernard",
    "chloe": "Chloé Laurent",
    "hugo": "Hugo Petit",
    "ines": "Inès Robert",
    "lucas": "Lucas Moreau",
    "salome": "Salomé Dubois",
    "yanis": "Yanis Roux",
}


def seed_thread(connection, case, customer, message, seeded_at):
    if connection.execute(
        sa.select(db.customer_reports.c.id)
        .where(db.customer_reports.c.case_id == case["case_id"])
        .limit(1)
    ).first():
        return
    chat = identifier("CUSTOMER-CHAT")
    report = identifier("CUSTOMER-REPORT")
    connection.execute(
        db.customer_conversations.insert().values(
            id=chat,
            customer_id=customer,
            selected_order_id=case["order_id"],
            selected_shipment_id=case["shipment_id"],
            created_at=seeded_at,
        )
    )
    connection.execute(
        db.customer_reports.insert().values(
            id=report,
            store_id=STORE_ID,
            order_id=case["order_id"],
            customer_id=customer,
            conversation_id=chat,
            request_id=report,
            case_id=case["case_id"],
            shipment_id=case["shipment_id"],
            message=message,
            created_at=seeded_at,
        )
    )
    connection.execute(
        db.customer_messages.insert().values(
            conversation_id=chat,
            request_id=report,
            message=message,
            response={
                "intent": "report_nonreceipt",
                "text": "We received your request and will check your parcel.",
                "case_id": case["case_id"],
            },
            created_at=seeded_at,
        )
    )
    event(
        connection,
        case["case_id"],
        "customer_report_received",
        {"report_id": report, "message": message},
        seeded_at,
    )


def seed_sweep_threads(connection, *, skip_orders=()):
    seeded_at = connection.scalar(
        sa.select(db.seed_versions.c.created_at).where(db.seed_versions.c.id == SWEEP_SEED_ID)
    )
    for order, mechanic, _, customer, _ in SWEEP_CASES:
        if order in skip_orders:
            continue
        case = (
            connection.execute(
                sa.select(db.delivery_case_links).where(
                    db.delivery_case_links.c.store_id == STORE_ID,
                    db.delivery_case_links.c.order_id == order,
                )
            )
            .mappings()
            .one()
        )
        message = (
            "Could you check when my parcel is due?"
            if mechanic == "FLIGHT"
            else "My parcel hasn’t arrived. Could you check what happened?"
        )
        seed_thread(connection, case, customer, message, seeded_at)


def seed(engine, *, order_ids=None, distinct_conflict_owner=False, sweep=False, connection=None):
    owners = OWNERS
    if distinct_conflict_owner:
        name, orders = OWNERS["camille"]
        owners = {
            **OWNERS,
            "camille": (name, tuple(order for order in orders if order != "CONFLICT")),
            "chloe": ("Chloé Laurent", ("CONFLICT",)),
        }
    if sweep:
        identities = tuple(SWEEP_NAMES)
        owners = {
            customer: (
                name,
                tuple(order for order, _, _, owner, _ in SWEEP_CASES if owner == customer)
                + tuple(
                    order
                    for index, order in enumerate(SWEEP_REGULAR_ORDERS)
                    if identities[index % len(identities)] == customer
                ),
            )
            for customer, name in SWEEP_NAMES.items()
        }

    with nullcontext(connection) if connection is not None else engine.begin() as c:
        available = set(
            c.execute(sa.select(db.orders.c.id).where(db.orders.c.store_id == STORE_ID)).scalars()
        )
        for identity, (name, orders) in owners.items():
            c.execute(
                insert(db.customers)
                .values(id=identity, store_id=STORE_ID, display_name=name)
                .on_conflict_do_nothing()
            )
            for order in orders:
                if order_ids is not None and order not in order_ids:
                    continue
                actual = order if order in available else f"DEMO-{order}"
                if actual in available:
                    c.execute(
                        insert(db.customer_orders)
                        .values(customer_id=identity, store_id=STORE_ID, order_id=actual)
                        .on_conflict_do_nothing()
                    )


if __name__ == "__main__":
    engine = database_engine()
    try:
        seed(engine)
    finally:
        engine.dispose()

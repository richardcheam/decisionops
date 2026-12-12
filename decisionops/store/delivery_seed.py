"""Synthetic France delivery scenarios; historical commerce-demo-v1 is untouched.

Run against an isolated migrated demo database. Repeating seed preserves staff
work, reservations, events and the original clock.
"""

import argparse
from contextlib import ExitStack
from datetime import datetime, timedelta
import json

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from decisionops.store import schema as db
from decisionops.domain.cases import clock
from decisionops.store.delivery import (
    SimulatedCarrier,
    aware,
    ingest_event,
    scan,
    report,
    week_bounds,
    _lock,
)
from decisionops.store.database import database_engine
from decisionops.store.order_numbers import LEGACY_ORDER_NUMBERS

SEED_ID = "commerce-delivery-fr-v1"
COMPACT_SEED_ID = "commerce-delivery-fr-compact-v3"
COMPACT_ORDERS_BY_VERSION = {
    "commerce-delivery-fr-compact-v1": ("LYON", "OVERDUE"),
    "commerce-delivery-fr-compact-v2": ("LYON", "OVERDUE", "CONFLICT"),
    COMPACT_SEED_ID: ("LYON", "OVERDUE", "CONFLICT"),
}
SWEEP_SEED_ID = "commerce-delivery-fr-sweep-v1"
SWEEP_CASES = (
    ("LOST-1", "LYON", "Lyon", "camille", "canvas-tote"),
    ("LOST-2", "LYON", "Bordeaux", "alex", "linen-shirt"),
    ("LOST-3", "LYON", "Rennes", "chloe", "leather-pouch"),
    ("LOST-4", "LYON", "Nice", "hugo", "canvas-tote"),
    ("SWEEP-FLIGHT", "FLIGHT", "Nantes", "ines", "linen-shirt"),
    ("SWEEP-OVERDUE", "OVERDUE", "Lille", "lucas", "leather-pouch"),
    ("SWEEP-REPLACED", "REPLACED", "Marseille", "salome", "canvas-tote"),
    ("SWEEP-CONFLICT", "CONFLICT", "Saint-Denis", "yanis", "linen-shirt"),
    ("SWEEP-HISTORY", "HISTORY", "Paris", "camille", "leather-pouch"),
    ("SWEEP-SPLIT", "SPLIT", "Nantes", "alex", "canvas-tote"),
    ("SWEEP-OUTAGE", "OUTAGE", "Lille", "chloe", "linen-shirt"),
    ("SWEEP-NONRECEIPT", "NONRECEIPT", "Marseille", "hugo", "leather-pouch"),
)
SWEEP_REGULAR_ORDERS = tuple(f"REGULAR-{number}" for number in range(1, 11))
STORE_ID = "demo-store"
VARIANT_PRICES = {"canvas-tote": 2900, "linen-shirt": 3900, "leather-pouch": 2900}
COMPACT_VARIANTS = {"OVERDUE": "linen-shirt", "CONFLICT": "leather-pouch"}
LEGACY_CASES = (
    ("ONTIME", "Paris", "delivered", False),
    ("SAINTDENIS", "Saint-Denis", "delivered", False),
    ("NONRECEIPT", "Marseille", "delivered", True),
    ("LYON", "Lyon", "lost", False),
    ("OVERDUE", "Lille", "in_transit", False),
    ("SPLIT", "Nantes", "lost", False),
    ("HISTORY", "Paris", "lost", False),
    ("REPLACED", "Marseille", "lost", False),
    ("OUTAGE", "Lille", "unknown", False),
    ("CONFLICT", "Saint-Denis", "lost", False),
    ("FLIGHT", "Nantes", "in_transit", False),
)


def order_specs(seed_id):
    if seed_id == SWEEP_SEED_ID:
        statuses = {mechanic: status for mechanic, _, status, _ in LEGACY_CASES}
        for number, (order, mechanic, city, _, variant) in enumerate(SWEEP_CASES, 10501):
            yield (
                order,
                mechanic,
                city,
                statuses[mechanic],
                mechanic in ("NONRECEIPT", "FLIGHT"),
                variant,
                f"#FR-{number}",
            )
        variants = tuple(VARIANT_PRICES)
        for index, order in enumerate(SWEEP_REGULAR_ORDERS):
            yield (
                order,
                "NORMAL",
                "Paris",
                "delivered" if index < 6 else "in_transit",
                False,
                variants[index % len(variants)],
                f"#FR-{10513 + index}",
            )
        return
    for order, city, status, nonreceipt in LEGACY_CASES:
        if seed_id == SEED_ID or order in COMPACT_ORDERS_BY_VERSION[seed_id]:
            variant = (
                COMPACT_VARIANTS.get(order, "canvas-tote") if seed_id != SEED_ID else "canvas-tote"
            )
            yield order, order, city, status, nonreceipt, variant, LEGACY_ORDER_NUMBERS[order]


def seed(engine, now=None, *, compact=False, sweep=False, connection=None):
    if compact and sweep:
        raise ValueError("Choose one demo seed profile")
    with ExitStack() as context:
        c = connection
        if c is None:
            c = context.enter_context(
                engine.connect().execution_options(isolation_level="READ COMMITTED")
            )
            context.enter_context(c.begin())
        _lock(c, STORE_ID)
        existing = c.execute(
            sa.select(db.seed_versions.c.id).where(
                db.seed_versions.c.id.in_((SEED_ID, *COMPACT_ORDERS_BY_VERSION, SWEEP_SEED_ID))
            )
        ).scalar_one_or_none()
        if existing:
            return {"event": "already_seeded", "seed_version": existing}
        seed_id = SWEEP_SEED_ID if sweep else COMPACT_SEED_ID if compact else SEED_ID
        now = aware(clock(c, now))
        start, _ = week_bounds(now)
        c.execute(
            db.policies.insert().values(
                id="demo-fr-policy-v1",
                store_id=STORE_ID,
                version=100,
                allow_confirmed_loss=True,
                max_units=10,
                carrier_max_age_seconds=86400,
            )
        )
        c.execute(
            insert(db.inventory)
            .values(store_id=STORE_ID, variant_id="canvas-tote", on_hand=100, reserved=0)
            .on_conflict_do_nothing()
        )
        if compact or sweep:
            c.execute(
                insert(db.inventory)
                .values(
                    [
                        {"store_id": STORE_ID, "variant_id": variant, "on_hand": 25, "reserved": 0}
                        for variant in COMPACT_VARIANTS.values()
                    ]
                )
                .on_conflict_do_nothing()
            )
        for order, suffix, city, status, nonreceipt, variant, display_number in order_specs(
            seed_id
        ):
            quantity = 2 if suffix == "SPLIT" else 1
            price = VARIANT_PRICES[variant]
            c.execute(
                db.orders.insert().values(
                    id=order,
                    store_id=STORE_ID,
                    policy_id="demo-fr-policy-v1",
                    currency="EUR",
                    resolution_history_complete=suffix != "HISTORY",
                    display_number=display_number,
                )
            )
            if any(col["name"] == "contact_email" for col in sa.inspect(c).get_columns("orders")):
                # Fictional guest contact: history is matched by it when no account is linked.
                c.execute(
                    db.orders.update()
                    .where(db.orders.c.id == order)
                    .values(contact_email=f"{display_number.strip('#').lower()}@guest.example.test")
                )
            c.execute(
                db.order_lines.insert().values(
                    order_id=order, variant_id=variant, quantity=quantity, unit_price_minor=price
                )
            )
            c.execute(
                db.payments.insert().values(
                    order_id=order, status="paid", amount_minor=price * quantity, currency="EUR"
                )
            )
            for parcel_suffix in ("-A", "-B") if suffix == "SPLIT" else ("",):
                shipment = "PARCEL-" + order + parcel_suffix
                second_sweep_parcel = sweep and parcel_suffix == "-B"
                parcel_status = "in_transit" if second_sweep_parcel else status
                has_time = (
                    parcel_status == "delivered"
                    or suffix in ("FLIGHT", "NORMAL")
                    or second_sweep_parcel
                )
                c.execute(
                    db.shipments.insert().values(
                        id=shipment,
                        order_id=order,
                        fulfilment_status="shipped",
                        carrier_status="unknown",
                        carrier_observed_at=now,
                    )
                )
                c.execute(
                    db.shipment_lines.insert().values(
                        shipment_id=shipment, order_id=order, variant_id=variant, quantity=1
                    )
                )
                c.execute(
                    db.delivery_parcels.insert().values(
                        shipment_id=shipment,
                        order_id=order,
                        store_id=STORE_ID,
                        city=city,
                        dispatch_origin="Paris",
                        dispatched_at=now - timedelta(days=8),
                        promised_at=now + timedelta(days=1)
                        if has_time
                        else now - timedelta(days=1),
                        reported_nonreceipt=nonreceipt,
                    )
                )
                external = (
                    "lyon-loss"
                    if not sweep and suffix == "LYON"
                    else order.lower() + parcel_suffix + "-event"
                )
                ingest_event(
                    c,
                    STORE_ID,
                    shipment,
                    "fixture",
                    external,
                    parcel_status,
                    max(now - timedelta(hours=1), start)
                    if parcel_status == "delivered"
                    else now - timedelta(hours=1),
                    {"verified": suffix != "OUTAGE"},
                    now=now,
                )
                if suffix == "LYON" and (not sweep or order == "LOST-4"):
                    ingest_event(
                        c,
                        STORE_ID,
                        shipment,
                        "fixture",
                        "lost-4-late-transit" if sweep else "lyon-late-transit",
                        "in_transit",
                        now - timedelta(days=3),
                        {
                            "verified": True,
                            "note": "Received after confirmed loss; earlier carrier event time",
                        },
                        now=now,
                    )
                if suffix == "CONFLICT":
                    ingest_event(
                        c,
                        STORE_ID,
                        shipment,
                        "fixture",
                        "conflicting-delivery",
                        "delivered",
                        start - timedelta(hours=2),
                        {
                            "verified": True,
                            "note": "Opposing authoritative terminal record",
                            "proof_of_delivery": "Carrier records a signature, but the recipient is unidentified.",
                            "pickup_record": "The pickup point has no collection record for this parcel.",
                        },
                        now=now,
                    )
                if suffix == "OUTAGE":
                    SimulatedCarrier().set_available(c, STORE_ID, shipment, False, now)
            if suffix == "REPLACED":
                c.execute(
                    db.resolutions.insert().values(
                        id="PRIOR-REPLACEMENT",
                        order_id=order,
                        variant_id=variant,
                        quantity=1,
                        kind="replacement",
                    )
                )
        c.execute(db.seed_versions.insert().values(id=seed_id, created_at=now))
        scan(c, STORE_ID, now)
        summary = report(c, STORE_ID, now)
        return {
            "event": "seeded",
            "seed_version": seed_id,
            "clock": now.isoformat(),
            "completed": summary["completed"],
            "open": summary["open"],
            "overdue": summary["overdue"],
            "exceptions": summary["exceptions"],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--now", help="Explicit ISO demo clock with timezone; default database clock"
    )
    args = parser.parse_args()
    engine = database_engine()
    try:
        print(json.dumps(seed(engine, datetime.fromisoformat(args.now) if args.now else None)))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()

"""Prepare fictional recording cases and arm the scheduled-sweep shot on cue."""

import argparse
from datetime import timedelta
import json

import sqlalchemy as sa

from decisionops.domain.cases import clock
from decisionops.store import schema as db
from decisionops.store.customer_seed import seed_thread
from decisionops.store.database import database_engine
from decisionops.store.delivery import _lock, ingest_event, scan, timeline
from decisionops.store.delivery_seed import STORE_ID

SEED_ID = "commerce-recording-v1"
MANUAL_ORDER = "LOST-1"
SWEEP_ORDER = "REGULAR-10"
SWEEP_PARCEL = f"PARCEL-{SWEEP_ORDER}"
AUTO_PARCEL = "PARCEL-REGULAR-9"
HARD_ORDER = "REGULAR-1"
HARD_PARCEL = f"PARCEL-{HARD_ORDER}"
CONFLICT_PARCEL = "PARCEL-SWEEP-CONFLICT"
# The customer's own address. Their notice photo shows it; the carrier's proof shows a door at
# another number, which the code, not a model, flags.
CONFLICT_ADDRESS = "9 rue des Lilas"
ARMED_EVENT = "recording-sweep-armed"
SIGNED_NOTE = (
    "Fictional carrier dispatch note. Signed by M. Renard at the reception desk "
    "at 17 rue des Bleuets, Saint-Denis. The attached proof is dated 2026-04-04. "
    "The desk's collection ledger does not identify who collected parcel #FR-10508. Signed, R. Aubert, carrier dispatch."
)


def seeded(connection):
    return connection.scalar(
        sa.select(db.seed_versions.c.created_at).where(db.seed_versions.c.id == SEED_ID)
    )


def _set_promise(connection, parcel, promised_at):
    connection.execute(
        db.delivery_parcels.update()
        .where(
            db.delivery_parcels.c.store_id == STORE_ID, db.delivery_parcels.c.shipment_id == parcel
        )
        .values(promised_at=promised_at)
    )


def _loss(connection, parcel, reference, now):
    ingest_event(
        connection,
        STORE_ID,
        parcel,
        "fictional-carrier",
        reference,
        "lost",
        now,
        {},
        verified=True,
        now=now,
    )


def seed_cases(connection, now):
    # The portfolio seeder holds the shop fence and transaction for this setup.
    _set_promise(connection, SWEEP_PARCEL, now + timedelta(days=30))
    _loss(connection, SWEEP_PARCEL, "recording-sweep-staged", now)
    _set_promise(connection, AUTO_PARCEL, now - timedelta(hours=1))
    _loss(connection, AUTO_PARCEL, "recording-on-loss", now)
    ingest_event(
        connection,
        STORE_ID,
        CONFLICT_PARCEL,
        "fixture",
        "recording-signed-proof",
        "delivered",
        now,
        {"note": SIGNED_NOTE},
        verified=True,
        now=now,
    )

    # The initial nonreceipt report keeps this case in the staff queue. The
    # customer has since received the parcel, but the damage awaits staff review.
    connection.execute(
        db.delivery_parcels.update()
        .where(db.delivery_parcels.c.shipment_id == HARD_PARCEL)
        .values(reported_nonreceipt=True)
    )
    cases = {case["order_id"]: case for case in scan(connection, STORE_ID, now)}
    seed_thread(
        connection,
        cases[HARD_ORDER],
        "camille",
        "I reported the parcel missing. It arrived later, but the canvas tote is damaged. "
        "I can show a photo of the tear.",
        now,
    )
    seed_photos(connection, now, cases)
    connection.execute(db.seed_versions.insert().values(id=SEED_ID, created_at=now))


def _owner(connection, order):
    return connection.scalar(
        sa.select(db.customer_orders.c.customer_id).where(db.customer_orders.c.order_id == order)
    )


def seed_photos(connection, now, cases=None):
    """FR-10508: the customer's photo of a notice against the carrier's proof of delivery.

    Photos enter through the same checks as real uploads; the carrier proof sits behind the
    carrier port, which the worker reads. Camille's torn tote (the damaged-item case) has her
    photo when that case exists. Safe to call twice.
    """
    from decisionops.domain import evidence_images as images
    from decisionops.store import demo_images

    if connection.scalar(sa.select(sa.func.count()).select_from(db.evidence_images)):
        return
    if cases is None:
        cases = {row["order_id"]: row for row in scan(connection, STORE_ID, now)}
    conflict = cases.get("SWEEP-CONFLICT")
    if conflict:
        images.add_image(
            connection,
            STORE_ID,
            f"seed:{conflict['case_id']}",
            "customer_photo",
            "label",
            demo_images.parcel_label_photo(),
            customer_id=_owner(connection, "SWEEP-CONFLICT"),
            case_id=conflict["case_id"],
            now=now,
        )
        connection.execute(
            db.delivery_parcels.update()
            .where(db.delivery_parcels.c.shipment_id == conflict["shipment_id"])
            .values(delivery_address=CONFLICT_ADDRESS)
        )
        connection.execute(
            db.carrier_proofs.insert().values(
                id="POD-" + conflict["shipment_id"],
                shipment_id=conflict["shipment_id"],
                delivered_at=now - timedelta(days=1),
                photo=demo_images.doorstep_proof_photo(),
                signature=demo_images.signature_image(),
                latitude=48.9362,
                longitude=2.3574,
                location_label="Reception desk, 17 rue des Bleuets, Saint-Denis (fictional)",
            )
        )
    hard = cases.get(HARD_ORDER)
    if hard:
        images.add_image(
            connection,
            STORE_ID,
            f"seed:{hard['case_id']}",
            "customer_photo",
            "damage",
            demo_images.torn_tote_photo(),
            customer_id=_owner(connection, HARD_ORDER),
            case_id=hard["case_id"],
            now=now,
        )


def arm_loss(connection, *, now=None):
    """Make the staged loss overdue. A worker or staff sweep handles the case."""
    _lock(connection, STORE_ID)
    if not seeded(connection):
        raise ValueError("Start a fresh local demo with COMMERCE_DEMO_RECORDING=1 first.")
    result = {"order": "#FR-10522", "customer": "alex"}
    if any(
        row["external_id"] == ARMED_EVENT for row in timeline(connection, STORE_ID, SWEEP_PARCEL)
    ):
        return {**result, "event": "already_armed"}
    now = clock(connection, now)
    _set_promise(connection, SWEEP_PARCEL, now - timedelta(hours=1))
    _loss(connection, SWEEP_PARCEL, ARMED_EVENT, now)
    return {**result, "event": "armed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm-loss", action="store_true", required=True)
    parser.parse_args()
    engine = database_engine()
    try:
        with engine.connect().execution_options(isolation_level="READ COMMITTED") as connection:
            with connection.begin():
                result = arm_loss(connection)
        print(json.dumps(result))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()

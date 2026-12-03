"""Add optional resolution cases to a dedicated fictional sweep database."""

from datetime import timedelta

import sqlalchemy as sa

from decisionops.domain.cases import clock, open_case, verify_resolution_claim
from decisionops.domain.read_tools import AssessmentRequest
from decisionops.store import schema as db
from decisionops.store.delivery import _lock, scan
from decisionops.store.delivery_seed import STORE_ID, SWEEP_SEED_ID, VARIANT_PRICES

EXAMPLES = (
    "damaged",
    "damaged",
    "wrong_item",
    "wrong_item",
    "missing_item",
    "missing_item",
    "very_late",
    "very_late",
)


def seed_resolution_cases(connection):
    _lock(connection, STORE_ID)
    if set(connection.scalars(sa.select(db.seed_versions.c.id))) != {SWEEP_SEED_ID}:
        raise ValueError("Resolution examples require the dedicated sweep demo")
    now = clock(connection)
    case_ids = []
    for index, claim in enumerate(EXAMPLES, 1):
        order_id, shipment_id = f"REGULAR-{index}", f"PARCEL-REGULAR-{index}"
        existing = connection.scalar(
            sa.select(db.delivery_case_links.c.case_id).where(
                db.delivery_case_links.c.store_id == STORE_ID,
                db.delivery_case_links.c.shipment_id == shipment_id,
            )
        )
        if existing:
            case_ids.append(existing)
            continue
        variant = connection.scalars(
            sa.select(db.order_lines.c.variant_id).where(db.order_lines.c.order_id == order_id)
        ).one()
        if claim == "missing_item":
            other = next(item for item in VARIANT_PRICES if item != variant)
            price = VARIANT_PRICES[other]
            connection.execute(
                db.order_lines.insert().values(
                    order_id=order_id, variant_id=other, quantity=1, unit_price_minor=price
                )
            )
            connection.execute(
                db.shipment_lines.insert().values(
                    order_id=order_id, shipment_id=shipment_id, variant_id=other, quantity=1
                )
            )
            connection.execute(
                db.payments.update()
                .where(db.payments.c.order_id == order_id)
                .values(amount_minor=db.payments.c.amount_minor + price)
            )
        if claim == "very_late":
            connection.execute(
                db.delivery_parcels.update()
                .where(db.delivery_parcels.c.shipment_id == shipment_id)
                .values(promised_at=now - timedelta(days=2))
            )
        case = open_case(connection, AssessmentRequest(order_id, shipment_id, {variant: 1}), now)
        connection.execute(
            db.delivery_case_links.insert().values(
                case_id=case["id"],
                order_id=order_id,
                shipment_id=shipment_id,
                store_id=STORE_ID,
                active=True,
            )
        )
        if claim != "very_late":
            verify_resolution_claim(
                connection,
                case["id"],
                claim,
                "fixture-reviewer",
                photo_reference=f"fictional-damage-photo-{index}" if claim == "damaged" else None,
            )
        case_ids.append(case["id"])
    scan(connection, STORE_ID, now)
    return case_ids

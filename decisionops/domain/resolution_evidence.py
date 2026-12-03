"""Load authoritative facts used by versioned resolution proposals."""

import sqlalchemy as sa

from decisionops.store import schema as db


def nonreceipt_eligibility(connection, request, assessment, now):
    from decisionops.store.delivery import _projection, timeline

    order = connection.execute(
        sa.select(db.orders.c.currency).where(db.orders.c.id == request.order_id)
    ).one_or_none()
    parcel = (
        connection.execute(
            sa.select(db.delivery_parcels).where(
                db.delivery_parcels.c.shipment_id == request.shipment_id,
                db.delivery_parcels.c.order_id == request.order_id,
            )
        )
        .mappings()
        .one_or_none()
    )
    if order is None or parcel is None:
        return None

    events = timeline(connection, parcel["store_id"], request.shipment_id)
    status, _, conflict = _projection(
        [row for row in events if row["event_at"] <= now and row["received_at"] <= now],
        parcel["feed_available"],
    )
    lines = dict(
        connection.execute(
            sa.select(db.order_lines.c.variant_id, db.order_lines.c.unit_price_minor).where(
                db.order_lines.c.order_id == request.order_id
            )
        )
        .tuples()
        .all()
    )
    if not request.items.keys() <= lines.keys():
        return None
    facts = dict(assessment["facts"])
    facts.update(
        loss_confirmed=facts.get("loss_confirmed") is True and status == "lost",
        evidence_conflict=conflict,
    )
    if facts.get("policy_permits") is not True:
        return None
    return {
        "claim_type": "not_received",
        "facts": facts,
        "quantity": sum(request.items.values()),
        "item_value_minor": sum(lines[variant] * qty for variant, qty in request.items.items()),
        "currency": order.currency,
        "evidence_versions": {"carrier_events": [row["id"] for row in events]},
    }

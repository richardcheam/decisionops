"""Load authoritative facts used by versioned resolution proposals."""

import sqlalchemy as sa

from decisionops.store import schema as db


def resolution_eligibility(connection, request, assessment, now, *, case_id=None):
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
    claim_type = "not_received"
    versions = {"carrier_events": [row["id"] for row in events]}
    if case_id is not None:
        verified = (
            connection.execute(
                sa.select(db.verified_resolution_claims).where(
                    db.verified_resolution_claims.c.case_id == case_id
                )
            )
            .mappings()
            .one_or_none()
        )
        if verified is not None:
            if verified["request"] != assessment["request"]:
                return None
            claim_type = verified["claim_type"]
            versions["staff_claim"] = verified["revision"]
            facts.update(
                delivered=status == "delivered",
                damage_photo_verified=bool(verified["photo_reference"]),
                wrong_item_verified=claim_type == "wrong_item",
                item_missing_verified=claim_type == "missing_item",
                multi_item_order=len(lines) > 1,
            )
    if claim_type == "not_received" and facts.get("policy_permits") is not True:
        return None
    return {
        "claim_type": claim_type,
        "case_id": case_id,
        "facts": facts,
        "quantity": sum(request.items.values()),
        "item_value_minor": sum(lines[variant] * qty for variant, qty in request.items.items()),
        "currency": order.currency,
        "evidence_versions": versions,
    }

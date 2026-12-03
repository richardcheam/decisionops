"""Build staff-only work-ups from persisted, parcel-scoped carrier records."""

import sqlalchemy as sa

from decisionops.agents.conflict_playbook import build_conflict_playbook
from decisionops.store import schema as db
from decisionops.store.delivery import _projection, timeline


def build_workup(connection, case, now):
    request = case["request"]
    parcel = connection.execute(
        sa.select(db.delivery_parcels.c.store_id, db.delivery_parcels.c.feed_available).where(
            db.delivery_parcels.c.order_id == case["order_id"],
            db.delivery_parcels.c.shipment_id == request["shipment_id"],
        )
    ).one_or_none()
    if parcel is None:
        return None
    records = [
        row
        for row in timeline(connection, parcel.store_id, request["shipment_id"])
        if row["event_at"] <= now and row["received_at"] <= now
    ]
    _, _, conflict = _projection(records, parcel.feed_available)
    if not conflict:
        return None

    def summary(field):
        values = [
            row["original"].get(field)
            for row in reversed(records)
            if row["verified"] and row["source"] == "fixture"
        ]
        return next(
            (value.strip() for value in values if isinstance(value, str) and value.strip()), None
        )

    graph = build_conflict_playbook(
        lambda case_id: summary("proof_of_delivery") if case_id == case["id"] else None,
        lambda case_id: summary("pickup_record") if case_id == case["id"] else None,
    )
    from decisionops.chat.conflict_questions import latest

    answer = latest(connection, case["id"], "conflict_question_answered")
    return graph.invoke(
        {
            "case_id": case["id"],
            **({"customer_reply": answer["answer"]} if answer else {}),
            "carrier_statuses": sorted({row["status"] for row in records if row["verified"]}),
        }
    )["result"]

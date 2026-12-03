"""Scope carrier notes to the selected case and save model findings for staff."""

import sqlalchemy as sa

from decisionops.domain.cases import clock, event, lock_case
from decisionops.store import schema as db


def load_note(connection, case_id, source_id):
    cases = db.cases
    records = db.carrier_events
    row = connection.execute(
        sa.select(records.c.original)
        .join(
            db.delivery_parcels,
            db.delivery_parcels.c.shipment_id == records.c.shipment_id,
        )
        .join(
            cases,
            sa.and_(
                cases.c.order_id == db.delivery_parcels.c.order_id,
                cases.c.request["shipment_id"].as_string() == records.c.shipment_id,
            ),
        )
        .where(cases.c.id == case_id, records.c.id == source_id)
    ).scalar_one_or_none()
    note = row.get("note") if isinstance(row, dict) else None
    if not isinstance(note, str) or not note.strip() or len(note) > 2000:
        raise LookupError("No readable carrier note is attached to this case")
    return note


def save_findings(connection, case_id, generation, source_id, note, findings, actor):
    case = lock_case(connection, case_id)
    if generation != case["generation"] or load_note(connection, case_id, source_id) != note:
        raise ValueError("Case evidence changed. Read the carrier note again.")
    if findings:
        event(
            connection,
            case_id,
            "carrier_note_read",
            {"source_id": source_id, "findings": findings, "actor": actor},
            clock(connection),
        )
    return {"findings": findings}

"""Read immutable structured override events for staff and offline evaluation."""

import sqlalchemy as sa

from decisionops.store import schema as db


def list_overrides(connection, store_id, *, limit=100):
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Choose between 1 and 500 override records")
    events = db.case_events
    return [
        dict(row)
        for row in connection.execute(
            sa.select(
                events.c.id, events.c.created_at, events.c.details, db.orders.c.display_number
            )
            .join(db.cases, db.cases.c.id == events.c.case_id)
            .join(db.orders, db.orders.c.id == db.cases.c.order_id)
            .where(events.c.kind == "recommendation_overridden", db.orders.c.store_id == store_id)
            .order_by(events.c.sequence.desc())
            .limit(limit)
        ).mappings()
    ]

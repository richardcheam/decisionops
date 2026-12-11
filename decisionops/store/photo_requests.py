"""Staff ask the customer for a photo; the customer adds it to their own case.

The request is a human button that sends one fixed template. The customer then sees an
"Add a photo" control on that case, behind their own login. Staff never upload evidence.
"""

import sqlalchemy as sa

from decisionops.chat.customer_updates import send_staff_reply
from decisionops.domain import evidence_images as images
from decisionops.domain.cases import clock, event, lock_case
from decisionops.store import schema as db

TEMPLATE = (
    "Could you add a photo of the problem? Open My cases, choose this order and use “Add a photo”."
)
KIND = "customer_photo_requested"


def _state(connection, case_id):
    events = db.case_events
    asked = connection.scalar(
        sa.select(sa.func.max(events.c.created_at)).where(
            events.c.case_id == case_id, events.c.kind == KIND
        )
    )
    count = connection.scalar(
        sa.select(sa.func.count()).where(events.c.case_id == case_id, events.c.kind == KIND)
    )
    return asked, count


def photo_requested(connection, store_id, case_id):
    """True while a request is open: asked, and no customer photo added since, under the limit."""
    asked, _ = _state(connection, case_id)
    if asked is None:
        return False
    table = db.evidence_images
    last, total = connection.execute(
        sa.select(sa.func.max(table.c.created_at), sa.func.count()).where(
            table.c.store_id == store_id,
            table.c.case_id == case_id,
            table.c.source == "customer_photo",
        )
    ).one()
    return (last is None or last < asked) and total < images.MAX_PER_REPORT


def request_photo(connection, store_id, case_id, actor):
    lock_case(connection, case_id)
    if photo_requested(connection, store_id, case_id):
        return {"status": "already_asked"}
    _, count = _state(connection, case_id)
    sent = send_staff_reply(
        connection, store_id, case_id, TEMPLATE, f"photo-request-{count + 1}", actor
    )
    event(connection, case_id, KIND, {"actor": actor}, clock(connection))
    return {"status": "sent", "sent_at": sent["sent_at"]}


def customer_add_photo(connection, store_id, case_id, customer_id, kind, data):
    reports = db.customer_reports
    owned = connection.scalar(
        sa.select(reports.c.case_id).where(
            reports.c.store_id == store_id,
            reports.c.case_id == case_id,
            reports.c.customer_id == customer_id,
        )
    )
    if owned is None:
        raise LookupError("Case not found")
    lock_case(connection, case_id)
    if not photo_requested(connection, store_id, case_id):
        raise images.ImageRejected("The shop has not asked for a photo on this case.")
    return images.add_image(
        connection,
        store_id,
        case_id,
        "customer_photo",
        kind,
        data,
        customer_id=customer_id,
        case_id=case_id,
        now=clock(connection),
    )

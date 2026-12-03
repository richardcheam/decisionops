"""In-app notices projected from committed facts and explicit staff replies."""

import sqlalchemy as sa

from decisionops.store import schema as db


STATUS_UPDATES = {
    "customer_report_received": (
        "Report received",
        "We received your report and will check what happened.",
    ),
    "adaptive_started": (
        "We’re looking into it",
        "We’re checking what happened to your parcel.",
    ),
    "escalated": (
        "Your parcel needs a closer look",
        "We’ve asked a team member to review your parcel.",
    ),
    "approved": (
        "Replacement approved",
        "We approved a replacement. We still need to prepare it.",
    ),
    "executed": (
        "Replacement being prepared",
        "We’ve set aside a replacement for you. It hasn’t shipped yet.",
    ),
    "approval_invalidated": (
        "Replacement under review",
        "We need to recheck your replacement before it can be prepared.",
    ),
    "policy_approval_cancelled": (
        "Your parcel is under review",
        "Our team is checking your report again. No new replacement has been set aside.",
    ),
    "carrier_recheck_completed": (
        "Parcel follow-up checked",
        "We’ve checked the carrier’s latest information for your parcel.",
    ),
    "closed": (
        "Case closed",
        "We’ve closed this case. Contact us if you still need help.",
    ),
}


def record_case_event(connection, event_id, case_id, kind, details, now):
    if kind == "staff_replied_to_customer":
        sent = connection.scalar(
            sa.select(db.case_messages.c.text).where(
                db.case_messages.c.id == details["message_id"],
                db.case_messages.c.case_id == case_id,
            )
        )
        if sent is None:
            raise RuntimeError("Staff reply is missing its message record")
        text = " ".join(sent.split())
        body = text if len(text) <= 200 else text[:199] + "…"
        notice_kind = "message"
        title = "New message from Maison Paris"
    else:
        if kind == "reviewed":
            kind = "approved" if details.get("decision") == "approve" else "closed"
        if kind == "sweep_detected" and details.get("notify_customer"):
            template = (
                "We noticed a parcel problem",
                f"We noticed a problem with your parcel for order {details['order_number']}. We’re looking into it.",
            )
        elif details.get("action") == "refund" and kind in ("approved", "executed"):
            template = (
                ("Refund approved", "We approved a refund for your order.")
                if kind == "approved"
                else ("Refund recorded", "We recorded a refund for your order.")
            )
        elif details.get("action") == "voucher" and kind in ("approved", "executed"):
            template = (
                ("Voucher approved", "We approved a voucher for your order.")
                if kind == "approved"
                else ("Voucher issued", "Your voucher code is " + details["voucher_code"] + ".")
            )
        elif details.get("action") == "wait_and_recheck" and kind in ("approved", "executed"):
            template = (
                ("Parcel recheck approved", "We approved a follow-up check on your parcel.")
                if kind == "approved"
                else (
                    "Parcel recheck scheduled",
                    "We’ve scheduled a follow-up check on your parcel.",
                )
            )
        else:
            template = STATUS_UPDATES.get(kind)
        if template is None:
            return
        notice_kind = "status"
        title, body = template

    owner = (
        connection.execute(
            sa.select(db.customer_orders)
            .join(db.cases, db.cases.c.order_id == db.customer_orders.c.order_id)
            .where(db.cases.c.id == case_id)
        )
        .mappings()
        .one_or_none()
    )
    if owner:
        connection.execute(
            db.customer_notifications.insert().values(
                id=event_id,
                customer_id=owner["customer_id"],
                store_id=owner["store_id"],
                case_id=case_id,
                order_id=owner["order_id"],
                kind=notice_kind,
                title=title,
                body=body,
                created_at=now,
            )
        )


def feed(connection, customer, store):
    table = db.customer_notifications
    scope = (table.c.customer_id == customer, table.c.store_id == store)
    unread_count = (
        sa.select(sa.func.count())
        .select_from(table)
        .where(*scope, table.c.read_at.is_(None))
        .correlate(None)
        .scalar_subquery()
    )
    rows = (
        connection.execute(
            sa.select(
                table.c.id,
                table.c.case_id,
                table.c.order_id,
                db.orders.c.display_number,
                table.c.kind,
                table.c.title,
                table.c.body,
                table.c.created_at,
                table.c.read_at,
                unread_count.label("unread"),
            )
            .join(db.orders, db.orders.c.id == table.c.order_id)
            .where(*scope)
            .order_by(table.c.created_at.desc(), table.c.id.desc())
            .limit(20)
        )
        .mappings()
        .all()
    )
    items = [dict(row) for row in rows]
    unread = rows[0]["unread"] if rows else 0
    for item in items:
        item.pop("unread")
    return {"items": items, "unread": unread}


def mark_read(connection, customer, store, ids, all_items):
    table = db.customer_notifications
    query = table.update().where(
        table.c.customer_id == customer, table.c.store_id == store, table.c.read_at.is_(None)
    )
    if not all_items:
        query = query.where(table.c.id.in_(ids))
    connection.execute(query.values(read_at=sa.func.clock_timestamp()))
    return feed(connection, customer, store)

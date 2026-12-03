"""Explicit staff sends to a customer who has a conversation for the case."""

import re

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from decisionops.domain.cases import clock, event, identifier
from decisionops.store import schema as db


PRIVATE_CODE = re.compile(
    r"\b(?:CASE|EVT|JOB|OP|REVIEW|CUSTOMER-CHAT|CUSTOMER-REPORT)-[0-9a-f]{32}\b"
    r"|\b(?:order_manifest|replacement_policy|carrier_loss|compensation_history)\b"
    r"|^\s*(?:staff|internal) note\s*:",
    re.IGNORECASE | re.MULTILINE,
)


def send_staff_reply(
    connection, store_id, case_id, message, request_id, actor, *, conflict_question=False
):
    """Persist one human send and its notice in the caller's transaction."""
    text = message.strip()
    if (
        not text
        or len(text) > 1000
        or any(ord(char) < 32 and char not in "\n\r\t" for char in text)
    ):
        raise ValueError("Keep the reply within 1–1,000 characters")
    if not 1 <= len(request_id) <= 128 or not request_id.strip():
        raise ValueError("Reply requires a request identity")
    if not 1 <= len(actor) <= 128:
        raise ValueError("Reply requires an authenticated staff account")

    reports = db.customer_reports
    conversations = db.customer_conversations
    target = (
        connection.execute(
            sa.select(reports, db.cases.c.request, db.orders.c.policy_id)
            .join(
                db.cases,
                sa.and_(
                    db.cases.c.id == reports.c.case_id, db.cases.c.order_id == reports.c.order_id
                ),
            )
            .join(db.orders, db.orders.c.id == reports.c.order_id)
            .join(conversations, conversations.c.id == reports.c.conversation_id)
            .where(reports.c.store_id == store_id, reports.c.case_id == case_id)
            .order_by(reports.c.created_at, reports.c.id)
            .limit(1)
            # Customer writes lock their conversation first, then touch the case.
            .with_for_update(of=conversations)
        )
        .mappings()
        .one_or_none()
    )
    if target is None:
        raise LookupError("No customer conversation is attached")

    private_values = (
        target["order_id"],
        target["shipment_id"],
        target["policy_id"],
        *target["request"]["items"],
    )
    if PRIVATE_CODE.search(text) or any(
        re.search(r"(?<![\w-])" + re.escape(value) + r"(?![\w-])", text) for value in private_values
    ):
        raise ValueError("Use customer-facing names and order references in the reply")

    if conflict_question:
        from decisionops.chat.conflict_questions import record_question

        record_question(connection, case_id, request_id, text, clock(connection))

    messages = db.case_messages
    message_id = identifier("REPLY")
    sent_at = clock(connection)
    inserted = connection.execute(
        insert(messages)
        .values(
            id=message_id,
            case_id=case_id,
            order_id=target["order_id"],
            store_id=store_id,
            customer_id=target["customer_id"],
            conversation_id=target["conversation_id"],
            request_id=request_id,
            author=actor,
            text=text,
            created_at=sent_at,
        )
        .on_conflict_do_nothing(constraint="uq_case_message_request")
        .returning(messages.c.created_at)
    ).scalar_one_or_none()
    if inserted is None:
        previous = connection.execute(
            sa.select(messages.c.text, messages.c.author, messages.c.created_at).where(
                messages.c.store_id == store_id,
                messages.c.case_id == case_id,
                messages.c.request_id == request_id,
            )
        ).one()
        if previous.text != text or previous.author != actor:
            raise ValueError("Reply request identity reused")
        sent_at = previous.created_at
    else:
        event(
            connection,
            case_id,
            "staff_replied_to_customer",
            {"actor": actor, "message_id": message_id, "message": text},
            sent_at,
        )
    return {"status": "sent", "sent_at": sent_at}


def replies(connection, customer_id, store_id):
    messages = db.case_messages
    return connection.execute(
        sa.select(messages.c.created_at, messages.c.id, messages.c.case_id, messages.c.text).where(
            messages.c.customer_id == customer_id, messages.c.store_id == store_id
        )
    ).mappings()

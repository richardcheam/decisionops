"""Track the single human-sent question and its owned customer answer."""

import sqlalchemy as sa

from decisionops.domain.cases import clock, event, lock_case
from decisionops.store import schema as db


def latest(connection, case_id, kind):
    return connection.scalar(
        sa.select(db.case_events.c.details)
        .where(db.case_events.c.case_id == case_id, db.case_events.c.kind == kind)
        .order_by(db.case_events.c.sequence.desc())
        .limit(1)
    )


def record_question(connection, case_id, request_id, message, now):
    lock_case(connection, case_id)
    previous = latest(connection, case_id, "conflict_question_sent")
    if previous:
        if previous["request_id"] == request_id:
            return
        raise ValueError("This case already has a conflict question")
    workup = latest(connection, case_id, "carrier_conflict_reviewed")
    if not workup or not workup.get("draft_question"):
        raise ValueError("No conflict question is available")
    event(
        connection,
        case_id,
        "conflict_question_sent",
        {
            "request_id": request_id,
            "question": message,
        },
        now,
    )


def pending_question(connection, case_id):
    sent = latest(connection, case_id, "conflict_question_sent")
    if sent and not latest(connection, case_id, "conflict_question_answered"):
        return sent["question"]
    return None


def answer_question(connection, customer, store, case_id, answer):
    from decisionops.chat.customer import case

    case(connection, customer, store, case_id)
    lock_case(connection, case_id)
    text = answer.strip()
    if not text or len(text) > 1000:
        raise ValueError("Provide an answer between 1 and 1,000 characters")
    previous = latest(connection, case_id, "conflict_question_answered")
    if previous and previous["answer"] == text:
        return {"status": "recorded"}
    if pending_question(connection, case_id) is None:
        raise ValueError("No question is waiting for an answer")
    event(connection, case_id, "conflict_question_answered", {"answer": text}, clock(connection))
    return {"status": "recorded"}

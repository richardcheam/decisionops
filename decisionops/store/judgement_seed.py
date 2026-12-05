"""Add four explicitly simulated recommendation paths to the fictional demo."""

import sqlalchemy as sa

from decisionops.domain.cases import clock, event
from decisionops.domain.judgement_cascade import HANDOFF
from decisionops.store import schema as db
from decisionops.store.resolution_seed import seed_resolution_cases

DEMO_EVENT = "judgement_demo_fixture"
FIXTURES = {
    7: {"options": ["wait_and_recheck"], "votes": [], "large": None},
    1: {"options": ["replace", "refund"], "votes": ["refund"] * 3, "large": None},
    2: {
        "options": ["replace", "refund"],
        "votes": ["replace", "replace", "refund"],
        "large": "replace",
    },
    3: {
        "options": ["replace", "refund"],
        "votes": ["replace", "refund", HANDOFF],
        "large": HANDOFF,
    },
}


def seed_judgement_cases(connection):
    cases = seed_resolution_cases(connection)
    now = clock(connection)
    for position, replay in FIXTURES.items():
        case_id = cases[position - 1]
        if read_demo_replay(connection, case_id):
            continue
        if position == 7:
            # One eligible action for a low-value item that is still in transit.
            order_id = "REGULAR-7"
            connection.execute(
                db.order_lines.update()
                .where(db.order_lines.c.order_id == order_id)
                .values(unit_price_minor=499)
            )
            connection.execute(
                db.payments.update()
                .where(db.payments.c.order_id == order_id)
                .values(amount_minor=499)
            )
        event(connection, case_id, DEMO_EVENT, replay, now)
    return [cases[position - 1] for position in FIXTURES]


def read_demo_replay(connection, case_id):
    return connection.scalar(
        sa.select(db.case_events.c.details)
        .where(db.case_events.c.case_id == case_id, db.case_events.c.kind == DEMO_EVENT)
        .order_by(db.case_events.c.sequence.desc())
        .limit(1)
    )

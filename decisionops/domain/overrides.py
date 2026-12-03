"""Validate the reason when staff disagree with a saved recommendation."""

from typing import Literal

import sqlalchemy as sa

from decisionops.store import schema as db

OverrideCode = Literal[
    "wrong_evidence", "policy_too_strict", "policy_too_lenient", "customer_context", "other"
]


def validate_override(code: OverrideCode | None, note: str | None):
    if code not in {
        "wrong_evidence",
        "policy_too_strict",
        "policy_too_lenient",
        "customer_context",
        "other",
    }:
        raise ValueError("Choose why you are overriding this recommendation")
    if note is not None and (not isinstance(note, str) or len(note.strip()) > 500):
        raise ValueError("Keep the override note within 500 characters")
    note = note.strip() if note else None
    if code == "other" and not note:
        raise ValueError("Add a note when choosing Other")
    return {"code": code, "note": note}


def record(connection, case, proposal, decision, actor, reason, now):
    from decisionops.domain.cases import event

    assessment = connection.scalar(
        sa.select(db.investigations.c.assessment).where(
            db.investigations.c.id == proposal["investigation_id"]
        )
    )
    lines = next(
        (
            read["details"]["records"]
            for read in assessment.get("read_tools", ())
            if read["requirement"] == "quantities_valid"
        ),
        [],
    )
    prices = {line["variant_id"]: line["unit_price_minor"] for line in lines}
    items = proposal["document"]["request"]["items"]
    value = (
        sum(prices[key] * quantity for key, quantity in items.items())
        if items.keys() <= prices.keys()
        else None
    )
    currency = connection.scalar(
        sa.select(db.orders.c.currency).where(db.orders.c.id == case["order_id"])
    )
    event(
        connection,
        case["id"],
        "recommendation_overridden",
        {
            "generation": case["generation"],
            "proposal_id": proposal["id"],
            "content_hash": proposal["content_hash"],
            "recommendation": proposal["document"].get("resolution", {}).get("action", "replace"),
            "value_minor": value,
            "currency": currency,
            "decision": decision,
            "actor": actor,
            **reason,
        },
        now,
    )

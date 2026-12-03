"""Operational measurements projected from committed store records."""

import sqlalchemy as sa

from decisionops.store import schema as db


def report(connection, store_id):
    cases = db.cases
    scoped = (
        sa.select(cases.c.id, cases.c.created_at)
        .join(db.orders, db.orders.c.id == cases.c.order_id)
        .where(db.orders.c.store_id == store_id)
        .subquery()
    )
    events = db.case_events
    operations = db.operations
    resolved = (
        connection.execute(
            sa.select(
                sa.func.count().label("resolved"),
                sa.func.count()
                .filter(db.reviews.c.actor.startswith("policy:"))
                .label("auto_resolved"),
                sa.func.percentile_cont(0.5)
                .within_group(
                    sa.extract(
                        "epoch",
                        operations.c.completed_at - scoped.c.created_at,
                    )
                )
                .label("median_resolution_seconds"),
            )
            .select_from(operations)
            .join(scoped, scoped.c.id == operations.c.case_id)
            .join(db.reviews, db.reviews.c.id == operations.c.review_id)
        )
        .mappings()
        .one()
    )
    proactive = connection.scalar(
        sa.select(sa.func.count(sa.distinct(events.c.case_id)))
        .join(scoped, scoped.c.id == events.c.case_id)
        .where(
            events.c.kind == "sweep_detected", events.c.details["before_report"].astext == "true"
        )
    )
    claims = db.carrier_claims
    filed = (
        connection.execute(
            sa.select(
                sa.func.count().label("claims_filed"),
                sa.func.count()
                .filter(claims.c.receipt["status"].astext == "accepted")
                .label("claims_accepted"),
                sa.func.coalesce(
                    sa.func.sum(claims.c.receipt["recovered_minor"].as_integer()), 0
                ).label("recovered_minor"),
            ).where(claims.c.store_id == store_id)
        )
        .mappings()
        .one()
    )
    return {
        **resolved,
        **filed,
        "detected_before_contact": proactive,
        "auto_resolved_share": resolved["auto_resolved"] / resolved["resolved"]
        if resolved["resolved"]
        else None,
    }

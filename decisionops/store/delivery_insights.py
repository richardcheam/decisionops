"""Aggregate store delivery cohorts by Paris dispatch week, carrier and city."""

from datetime import timedelta
from math import sqrt

import sqlalchemy as sa

from decisionops.domain.cases import clock
from decisionops.store import schema as db
from decisionops.store.delivery import week_bounds


def elevated(current, total, earlier, earlier_total):
    """One-sided two-proportion check with minimum expected cell sizes."""
    if not total or not earlier_total or current / total <= earlier / earlier_total:
        return False
    pooled = (current + earlier) / (total + earlier_total)
    if (
        min(
            total * pooled,
            total * (1 - pooled),
            earlier_total * pooled,
            earlier_total * (1 - pooled),
        )
        < 5
    ):
        return False
    standard_error = sqrt(pooled * (1 - pooled) * (1 / total + 1 / earlier_total))
    return (current / total - earlier / earlier_total) / standard_error > 1.645


def report(connection, store_id, now=None):
    now = clock(connection, now)
    week, _ = week_bounds(now)
    parcels, shipments, events = db.delivery_parcels, db.shipments, db.carrier_events
    claims = db.verified_resolution_claims
    carrier = (
        sa.select(events.c.source)
        .where(
            events.c.shipment_id == parcels.c.shipment_id,
            events.c.verified.is_(True),
            events.c.event_at <= now,
            events.c.received_at <= now,
        )
        .order_by(events.c.event_at, events.c.id)
        .limit(1)
        .correlate(parcels)
        .scalar_subquery()
    )
    damaged = sa.exists(
        sa.select(claims.c.case_id).where(
            claims.c.request["shipment_id"].astext == parcels.c.shipment_id,
            claims.c.claim_type == "damaged",
            claims.c.verified_at <= now,
        )
    ).correlate(parcels)
    cohort = (
        sa.select(
            sa.cast(
                sa.func.date_trunc(
                    "week", sa.func.timezone("Europe/Paris", parcels.c.dispatched_at)
                ),
                sa.Date,
            ).label("week"),
            sa.func.coalesce(carrier, "Unknown").label("carrier"),
            parcels.c.city,
            sa.and_(
                shipments.c.carrier_status == "lost", shipments.c.carrier_observed_at <= now
            ).label("lost"),
            damaged.label("damaged"),
        )
        .select_from(parcels)
        .join(shipments, shipments.c.id == parcels.c.shipment_id)
        .where(
            parcels.c.store_id == store_id,
            parcels.c.dispatched_at >= week - timedelta(weeks=4),
            parcels.c.dispatched_at <= now,
            shipments.c.fulfilment_status == "shipped",
        )
        .subquery()
    )
    rows = [
        dict(row)
        for row in connection.execute(
            sa.select(
                cohort.c.week,
                cohort.c.carrier,
                cohort.c.city,
                sa.func.count().label("parcels"),
                sa.func.count().filter(cohort.c.lost).label("lost"),
                sa.func.count().filter(cohort.c.damaged).label("damaged"),
            )
            .group_by(cohort.c.week, cohort.c.carrier, cohort.c.city)
            .order_by(cohort.c.week.desc(), cohort.c.carrier, cohort.c.city)
        ).mappings()
    ]
    totals = {"parcels": 0, "lost": 0, "damaged": 0}
    history = {}
    for row in rows:
        current = row["week"] == week.date()
        row["week"] = row["week"].isoformat()
        group = (row["carrier"], row["city"])
        target = totals if current else history.setdefault(group, dict.fromkeys(totals, 0))
        for key in totals:
            target[key] += row[key]
    alerts = []
    for row in rows:
        for kind in ("lost", "damaged"):
            row[kind + "_rate"] = f"{row[kind] / row['parcels']:.1%}"
            previous = history.get((row["carrier"], row["city"]))
            if (
                row["week"] == week.date().isoformat()
                and previous
                and elevated(
                    row[kind],
                    row["parcels"],
                    previous[kind],
                    previous["parcels"],
                )
            ):
                alerts.append({"carrier": row["carrier"], "city": row["city"], "kind": kind})
    return {
        "week": week.date().isoformat(),
        "current_week": totals,
        "groups": rows,
        "alerts": alerts,
    }

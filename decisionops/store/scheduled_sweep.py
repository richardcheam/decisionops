"""Run scheduled delivery scans and admit newly detected work to the bounded queue."""

from datetime import timedelta

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from decisionops.agents import batches
from decisionops.domain.cases import clock, event
from decisionops.store import schema as db
from decisionops.store.delivery import scan

INTERVAL = timedelta(minutes=15)


def run(connection, engine, store, mode, model=None, *, now=None, force=False):
    """Advance the store watermark in the same commit as detection and admission."""
    # Batch admissions take case locks. Acquire their store fence before scanning.
    batches._lock(connection, store)
    now = clock(connection, now)
    prior = connection.scalar(
        sa.select(db.delivery_sweeps.c.last_run_at).where(db.delivery_sweeps.c.store_id == store)
    )
    if prior and (now < prior or not force and now < prior + INTERVAL):
        return {"ran": False, "cases": 0, "notified": 0, "batch_ids": []}

    scan(connection, store, now)
    cases = db.cases
    links = db.delivery_case_links
    events = db.case_events
    reports = db.customer_reports
    owners = db.customer_orders
    # The first run excludes seeded/older alerts, while still including cases created
    # in this scan. Later ticks cover cases created by a read-path scan since last tick.
    rows = connection.execute(
        sa.select(cases.c.id, db.orders.c.display_number)
        .join(links, links.c.case_id == cases.c.id)
        .join(db.orders, db.orders.c.id == cases.c.order_id)
        .where(
            links.c.store_id == store,
            db.orders.c.store_id == store,
            links.c.active.is_(True),
            cases.c.status == "open",
            cases.c.generation == 0,
            cases.c.created_at >= (prior or now),
            ~sa.exists(
                sa.select(events.c.id).where(
                    events.c.case_id == cases.c.id, events.c.kind == "sweep_detected"
                )
            ),
        )
        .order_by(cases.c.created_at, cases.c.id)
    ).all()

    notified = 0
    for case_id, order_number in rows:
        reported = connection.scalar(
            sa.select(
                sa.exists(
                    sa.select(reports.c.id).where(
                        reports.c.store_id == store, reports.c.case_id == case_id
                    )
                )
            )
        )
        owned = connection.scalar(
            sa.select(
                sa.exists(
                    sa.select(owners.c.order_id)
                    .join(cases, cases.c.order_id == owners.c.order_id)
                    .where(cases.c.id == case_id, owners.c.store_id == store)
                )
            )
        )
        proactive = not reported and bool(order_number) and owned
        event(
            connection,
            case_id,
            "sweep_detected",
            {
                "before_report": not reported,
                "notify_customer": proactive,
                "order_number": order_number,
            },
            now,
        )
        notified += int(proactive)

    identities = [row.id for row in rows]
    batch_ids = []
    for offset in range(0, len(identities), batches.MAX_CASES):
        result = batches.start(
            connection,
            engine,
            store,
            "scheduled-sweep",
            identities[offset : offset + batches.MAX_CASES],
            mode,
            model,
        )
        batch_ids.append(result["batch_id"])
    connection.execute(
        insert(db.delivery_sweeps)
        .values(store_id=store, last_run_at=now)
        .on_conflict_do_update(index_elements=["store_id"], set_={"last_run_at": now})
    )
    return {"ran": True, "cases": len(rows), "notified": notified, "batch_ids": batch_ids}

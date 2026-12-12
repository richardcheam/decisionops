"""Store-scoped batch admission and progress over the durable investigation queue."""

import sqlalchemy as sa

from decisionops.domain.cases import clock, identifier
from decisionops.domain.proposals import document_hash
from decisionops.store import schema as db
from decisionops.store.delivery import _lock

MAX_ACTIVE = 3
MAX_CASES = 32
REPORT = "Staff requested a batch investigation."


def _cases(connection, store, case_ids, *, lock=False):
    query = (
        sa.select(db.cases, db.orders.c.display_number)
        .join(db.orders, db.orders.c.id == db.cases.c.order_id)
        .where(db.orders.c.store_id == store, db.cases.c.id.in_(case_ids))
        .order_by(db.cases.c.id)
    )
    if lock:
        query = query.with_for_update(of=db.cases)
    return {row["id"]: row for row in connection.execute(query).mappings()}


def _busy_cases(connection, case_ids):
    # Check after obtaining case locks, using a fresh READ COMMITTED snapshot.
    return set(
        connection.scalars(
            sa.select(db.jobs.c.case_id).where(
                db.jobs.c.case_id.in_(case_ids), db.jobs.c.status.in_(("queued", "running"))
            )
        )
    )


def _pending_batches(connection, store):
    table = db.investigation_batches
    return (
        connection.execute(
            sa.select(table)
            .where(table.c.store_id == store, table.c.pending_count > 0)
            .order_by(table.c.created_at, table.c.id)
        )
        .mappings()
        .all()
    )


def _start_response(identity, entries):
    return {"batch_id": identity, "entries": entries}


def start(connection, engine, store, actor, case_ids, mode, model, *, request_id=None):
    """Deduplicate retries and overlapping pending selections in one store transaction."""
    case_ids = list(dict.fromkeys(case_ids))
    if not 1 <= len(case_ids) <= MAX_CASES:
        raise ValueError(f"Select between 1 and {MAX_CASES} cases")
    selection_hash = document_hash({"case_ids": sorted(case_ids)})
    request_key = "id:" + request_id if request_id else "selection:" + selection_hash
    table = db.investigation_batches
    _lock(connection, store)
    saved = (
        connection.execute(
            sa.select(table).where(
                table.c.store_id == store,
                table.c.actor == actor,
                table.c.request_key == request_key,
            )
        )
        .mappings()
        .one_or_none()
    )
    if saved:
        if saved["selection_hash"] != selection_hash:
            raise ValueError("This request identity already belongs to a different case selection")
        return _start_response(saved["id"], saved["entries"])

    cases = _cases(connection, store, case_ids, lock=True)
    if len(cases) != len(case_ids):
        raise LookupError("Case not found")
    busy = _busy_cases(connection, case_ids)
    reserved = {
        row["case_id"]
        for batch in _pending_batches(connection, store)
        for row in batch["entries"]
        if row.get("pending")
    }
    entries = []
    for case_id in case_ids:
        case = cases[case_id]
        if case_id in busy or case_id in reserved:
            entries.append({"case_id": case_id, "skip": "A check is already queued"})
        elif case["status"] != "open" or case["generation"]:
            entries.append({"case_id": case_id, "skip": "This case has already been checked"})
        else:
            entries.append({"case_id": case_id, "pending": True})
    identity = identifier("BATCH")
    connection.execute(
        table.insert().values(
            id=identity,
            store_id=store,
            actor=actor,
            request_key=request_key,
            selection_hash=selection_hash,
            created_at=clock(connection),
            mode=mode,
            model=model,
            entries=entries,
            pending_count=sum(row.get("pending", False) for row in entries),
        )
    )
    _advance_locked(connection, engine, store)
    current = connection.scalar(sa.select(table.c.entries).where(table.c.id == identity))
    return _start_response(identity, current)


def advance(connection, engine, store):
    """Top up bounded admissions using only selections committed by authenticated staff."""
    _lock(connection, store)
    _advance_locked(connection, engine, store)


def _advance_locked(connection, engine, store):
    from decisionops.agents.investigation_worker import enqueue

    waiting = _pending_batches(connection, store)
    if not waiting:
        return
    active = connection.scalar(
        sa.select(sa.func.count())
        .select_from(
            db.adaptive_runs.join(db.cases, db.adaptive_runs.c.case_id == db.cases.c.id).join(
                db.orders, db.cases.c.order_id == db.orders.c.id
            )
        )
        .where(
            db.orders.c.store_id == store,
            db.adaptive_runs.c.state == "active",
            db.adaptive_runs.c.deadline > sa.func.clock_timestamp(),
        )
    )
    remaining = MAX_ACTIVE - active
    for batch in waiting:
        if remaining <= 0:
            break
        pending = batch["pending_count"]
        if not pending:
            continue
        entries = batch["entries"]
        pending_ids = [entry["case_id"] for entry in entries if entry.get("pending")]
        cases = _cases(connection, store, pending_ids, lock=True)
        busy = _busy_cases(connection, pending_ids)
        for entry in entries:
            if not entry.get("pending") or remaining <= 0:
                continue
            case_id = entry["case_id"]
            case = cases.get(case_id)
            if not case or case["status"] != "open" or case["generation"] or case_id in busy:
                entry["skip"] = "The case changed before its check started"
            else:
                run = enqueue(
                    connection,
                    engine,
                    case_id,
                    REPORT,
                    batch["id"] + ":" + case_id,
                    case["generation"],
                    batch["mode"],
                    model=batch["model"],
                )
                entry["run_id"] = run["id"]
                remaining -= 1
            entry.pop("pending")
            pending -= 1
        connection.execute(
            db.investigation_batches.update()
            .where(db.investigation_batches.c.id == batch["id"])
            .values(entries=entries, pending_count=pending)
        )


def _parcel(connection, store, shipment_id):
    return (
        connection.execute(
            sa.select(
                db.delivery_parcels.c.promised_at,
                db.delivery_parcels.c.feed_available,
                db.delivery_parcels.c.reported_nonreceipt,
                db.shipments.c.carrier_status,
                sa.exists(
                    sa.select(1).where(
                        db.delivery_triggers.c.store_id == store,
                        db.delivery_triggers.c.shipment_id == shipment_id,
                        db.delivery_triggers.c.kind == "carrier_conflict",
                        db.delivery_triggers.c.active.is_(True),
                    )
                ).label("conflict"),
                sa.exists(
                    sa.select(1).where(
                        db.delivery_triggers.c.store_id == store,
                        db.delivery_triggers.c.shipment_id == shipment_id,
                        db.delivery_triggers.c.kind == "customer_claim",
                        db.delivery_triggers.c.active.is_(True),
                    )
                ).label("claim"),
            )
            .join(db.shipments, db.shipments.c.id == db.delivery_parcels.c.shipment_id)
            .where(
                db.delivery_parcels.c.store_id == store,
                db.delivery_parcels.c.shipment_id == shipment_id,
            )
        )
        .mappings()
        .one_or_none()
    )


def _disposition(connection, case, parcel, now):
    from decisionops.domain.read_tools import AssessmentRequest, read_assessment

    if not parcel:
        return "manager", "shipment_missing", "Shipment records need review."
    if not parcel["feed_available"]:
        return "manager", "carrier_unavailable", "The carrier feed is unavailable."
    if parcel["claim"]:
        return "manager", "customer_claim", "The customer raised a claim a person must triage."
    if parcel["conflict"]:
        return "manager", "carrier_events_conflict", "The carrier reports both loss and delivery."
    assessment = read_assessment(connection, AssessmentRequest(**case["request"]), now)
    if "split_shipment" in assessment["scope_reasons"]:
        return (
            "manager",
            "partial_shipment",
            "The order was split between parcels. Confirm which items are affected.",
        )
    if parcel["reported_nonreceipt"] and parcel["carrier_status"] == "delivered":
        return "manager", "delivered_nonreceipt", "The customer disputes the delivery scan."
    has_no_compensation = assessment["facts"]["no_previous_compensation"]
    if has_no_compensation is False:
        return "waiting", "already_compensated", "Compensation has already been recorded."
    if has_no_compensation is None:
        return "manager", "history_incomplete", "The refund and replacement history needs checking."
    if parcel["carrier_status"] == "in_transit":
        if parcel["promised_at"] < now:
            return "waiting", "overdue_in_transit", "The parcel is late and still in transit."
        return "waiting", "still_in_transit", "The parcel is still within its delivery window."
    return "manager", "needs_review", "The delivery case needs staff review."


DRAFTS = {
    "proposal_ready": "Our team has reviewed your report and is checking the next steps for your delivery.",
    "still_in_transit": "The carrier shows your parcel in transit and within its delivery window.",
    "overdue_in_transit": "The carrier still shows your parcel in transit. We are checking the delay.",
    "already_compensated": "Our records show that compensation has already been issued for this order.",
    "replacement_created": "Our team has recorded a replacement for your order.",
}


def _row(connection, store, entry, case, now):
    from decisionops.agents import runs

    parcel = _parcel(connection, store, case["request"]["shipment_id"])
    carrier = parcel["carrier_status"] if parcel else None
    customer = connection.scalar(
        sa.select(db.customers.c.display_name)
        .join(db.customer_orders, db.customer_orders.c.customer_id == db.customers.c.id)
        .where(db.customer_orders.c.order_id == case["order_id"], db.customers.c.store_id == store)
        .order_by(db.customers.c.id)
        .limit(1)
    )
    names = customer.split(maxsplit=1) if customer else []
    elapsed = None
    if entry.get("skip"):
        state, reason, note = "skipped", "case_skipped", entry["skip"]
    elif entry.get("pending"):
        state, reason, note = "queued", "queued", "Waiting for an investigation slot."
    else:
        run = runs.inspect_connection(connection, entry["run_id"])
        step = next((step for step in reversed(run["steps"]) if step["kind"] == "terminal"), None)
        if step:
            elapsed = (step["created_at"] - run["created_at"]).total_seconds()
        if case["generation"] != run["generation"] or run["state"] == "stale":
            state, reason, note = "skipped", "case_changed", "The case changed after this check."
        elif run["job"].get("status") == "failed":
            state, reason, note = "failed", "investigation_failed", "The check did not complete."
        elif run["state"] == "active":
            state, reason, note = "running", "investigating", "Checking recorded delivery evidence."
        elif case["status"] == "executed":
            state, reason, note = "created", "replacement_created", "Replacement recorded."
        elif case["status"] in ("rejected", "escalated"):
            state, reason, note = "manager", case["status"], "The team is reviewing this case."
        elif (
            run["state"] == "proposed"
            and case["status"] in ("awaiting_review", "approved")
            and case["proposal_id"] == run["terminal"]["proposal_id"]
        ):
            state, reason, note = (
                "ready",
                "proposal_ready",
                "The proposal is ready for staff review.",
            )
        else:
            state, reason, note = _disposition(connection, case, parcel, now)

    draft = None
    if names and state in ("ready", "waiting", "manager", "created"):
        draft = DRAFTS.get(
            reason,
            "Our team is checking what happened with your delivery and will share an update.",
        )
    outcome = (
        "not_allowed"
        if reason == "already_compensated"
        else {"waiting": "no_action", "manager": "needs_human"}.get(state, state)
    )
    return {
        **entry,
        "state": state,
        "stage": case["status"],
        "number": case["display_number"] or "Order number unavailable",
        "customer": names[0] if names else None,
        "problem": {
            "lost": "Missing parcel",
            "in_transit": "Delivery in transit",
            "unknown": "Carrier records need review",
        }.get(carrier, "Delivery exception"),
        "note": note,
        "reason_code": reason,
        "elapsed_seconds": elapsed,
        "outcome": outcome,
        "draft": draft,
    }


def view(connection, store, identity):
    table = db.investigation_batches
    batch = (
        connection.execute(
            sa.select(table).where(table.c.store_id == store, table.c.id == identity)
        )
        .mappings()
        .one_or_none()
    )
    if batch is None:
        raise LookupError("Batch not found")
    cases = _cases(connection, store, [entry["case_id"] for entry in batch["entries"]])
    now = clock(connection)
    return {
        "id": identity,
        "started_at": batch["created_at"],
        "rows": [
            _row(connection, store, entry, cases[entry["case_id"]], now)
            for entry in batch["entries"]
            if entry["case_id"] in cases
        ],
    }

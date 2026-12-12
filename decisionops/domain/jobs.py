"""Durable no-model work scheduling; token/lease fence every business commit."""

from datetime import timedelta
import json
import sqlalchemy as sa

from decisionops.store import schema as db
from decisionops.domain.cases import clock, identifier, lock_case, investigate_case
from decisionops.domain.execution import execute
from decisionops.domain.read_tools import canonical


class LeaseLost(ValueError):
    """This process cannot change a job owned by another/current worker."""


def get_job(connection, job_id):
    row = (
        connection.execute(sa.select(db.jobs).where(db.jobs.c.id == job_id))
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ValueError("Job not found")
    return dict(row)


def enqueue(connection, case_id, action, operation_id=None):
    if action not in ("investigate", "execute") or (action == "execute") != bool(operation_id):
        raise ValueError("Use investigate without operation or execute with approved operation ID")
    case = lock_case(connection, case_id)
    # Do not acquire a job lock while holding the case: worker locks job -> case.
    current = (
        connection.execute(
            sa.select(db.jobs).where(
                sa.and_(db.jobs.c.case_id == case_id, db.jobs.c.status.in_(("queued", "running")))
            )
        )
        .mappings()
        .one_or_none()
    )
    if current:
        if current["action"] == action and current["operation_id"] == operation_id:
            return dict(current)
        raise ValueError("Case already has an in-flight job")
    if action == "investigate" and case["status"] == "executed":
        raise ValueError("Executed cases cannot be investigated")
    if action == "execute":
        approved = connection.execute(
            sa.select(db.reviews.c.operation_id).where(
                ~db.reviews.c.actor.startswith("policy:"),
                sa.and_(
                    db.reviews.c.id == case["approval_id"],
                    db.reviews.c.case_id == case_id,
                    db.reviews.c.generation == case["generation"],
                    db.reviews.c.proposal_id == case["proposal_id"],
                ),
            )
        ).scalar_one_or_none()
        if case["status"] != "approved" or approved != operation_id:
            raise ValueError("Execution job requires the active approved operation")
    now = clock(connection)
    job_id = identifier("JOB")
    connection.execute(
        db.jobs.insert().values(
            id=job_id,
            case_id=case_id,
            action=action,
            operation_id=operation_id,
            status="queued",
            attempts=0,
            created_at=now,
            updated_at=now,
        )
    )
    return get_job(connection, job_id)


def run_due_carrier_recheck(connection, now=None):
    """Read one scheduled parcel after its due time and record the result atomically."""
    from decisionops.domain.cases import event
    from decisionops.store.delivery import _projection, timeline

    now = clock(connection, now)
    followups = db.resolution_followups
    pending = (
        connection.execute(
            sa.select(followups.c.operation_id, db.operations.c.case_id, db.operations.c.request)
            .join(db.operations, db.operations.c.id == followups.c.operation_id)
            .where(
                followups.c.action == "wait_and_recheck",
                followups.c.checked_at.is_(None),
                followups.c.due_at <= now,
            )
            .order_by(followups.c.due_at, followups.c.operation_id)
            .limit(1)
            .with_for_update(of=followups, skip_locked=True)
        )
        .mappings()
        .one_or_none()
    )
    if pending is None:
        return None
    request = pending["request"]
    parcel = connection.execute(
        sa.select(db.delivery_parcels.c.store_id, db.delivery_parcels.c.feed_available).where(
            db.delivery_parcels.c.order_id == request["order_id"],
            db.delivery_parcels.c.shipment_id == request["shipment_id"],
        )
    ).one_or_none()
    status, conflict = "unknown", False
    if parcel is not None:
        history = timeline(connection, parcel.store_id, request["shipment_id"])
        status, _, conflict = _projection(
            [row for row in history if row["event_at"] <= now and row["received_at"] <= now],
            parcel.feed_available,
        )
    connection.execute(
        followups.update()
        .where(followups.c.operation_id == pending["operation_id"])
        .values(checked_at=now)
    )
    event(
        connection,
        pending["case_id"],
        "carrier_recheck_completed",
        {"carrier_status": status, "carrier_conflict": conflict},
        now,
    )
    return {"event": "carrier_recheck_completed", "case_id": pending["case_id"]}


def claim(connection, lease_seconds=30):
    if type(lease_seconds) is not int or not 1 <= lease_seconds <= 3600:
        raise ValueError("Lease seconds must be an integer from 1 to 3600")
    now = clock(connection)
    # Exhausted leases become a visible failure; no infinite retry loop.
    exhausted = (
        connection.execute(
            sa.select(db.jobs.c.id)
            .where(
                sa.and_(
                    db.jobs.c.action.in_(("investigate", "execute")),
                    db.jobs.c.status == "running",
                    db.jobs.c.lease_until <= now,
                    db.jobs.c.attempts >= 3,
                )
            )
            .with_for_update(skip_locked=True)
            .limit(100)
        )
        .scalars()
        .all()
    )
    if exhausted:
        connection.execute(
            db.jobs.update()
            .where(db.jobs.c.id.in_(exhausted))
            .values(
                status="failed", error_kind="AttemptsExhausted", lease_until=None, updated_at=now
            )
        )
    row = (
        connection.execute(
            sa.select(db.jobs)
            .where(
                sa.and_(
                    db.jobs.c.action.in_(("investigate", "execute")),
                    db.jobs.c.attempts < 3,
                    sa.or_(
                        db.jobs.c.status == "queued",
                        sa.and_(db.jobs.c.status == "running", db.jobs.c.lease_until <= now),
                    ),
                )
            )
            .order_by(db.jobs.c.created_at, db.jobs.c.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    token = identifier("LEASE")
    connection.execute(
        db.jobs.update()
        .where(db.jobs.c.id == row["id"])
        .values(
            status="running",
            token=token,
            lease_until=now + timedelta(seconds=lease_seconds),
            attempts=row["attempts"] + 1,
            error_kind=None,
            updated_at=now,
        )
    )
    return get_job(connection, row["id"])


def _execute(connection, case_id, operation_id):
    """Execute a confirmed operation. With the shop on MCP, the write goes through the port.

    The order is re-read first (a change makes the proposal stale and returns it to staff). The
    platform then verifies the signed token itself and writes in its own transaction; the local
    `execute` afterwards finds that committed operation and only reconciles it. Replacement and
    refund have port tools; the other resolutions are recorded by DecisionOps itself.
    """
    from decisionops.platforms import client

    if client.transport("shop") != "mcp":
        return execute(connection, case_id, operation_id)
    from decisionops.domain.cases import invalidate
    from decisionops.platforms import snapshot, tokens

    case = connection.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one()
    store = connection.scalar(
        sa.select(db.orders.c.store_id).where(db.orders.c.id == case["order_id"])
    )
    exists = connection.scalar(
        sa.select(db.operations.c.id).where(db.operations.c.id == operation_id)
    )
    if exists is None and case["status"] == "approved":
        changed = snapshot.gate(connection, dict(case))
        if changed:
            return invalidate(connection, dict(case), changed, clock(connection))
        binding = tokens.confirmed_execution(connection, store, case_id, operation_id)
        tool = {"replace": "create_replacement", "refund": "create_refund"}.get(binding["action"])
        if tool:
            token = tokens.mint_execution(connection, store, case_id, operation_id)
            getattr(client.shop(connection, store), tool)(token)
    return execute(connection, case_id, operation_id, check_source=False)


def complete(connection, job_id, token):
    row = (
        connection.execute(sa.select(db.jobs).where(db.jobs.c.id == job_id).with_for_update())
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ValueError("Job not found")
    if row["status"] == "completed":
        # Repairing graph state after business commit must not repeat domain writes.
        return row["outcome"]
    now = clock(connection)
    if row["status"] != "running" or row["token"] != token or row["lease_until"] <= now:
        raise LeaseLost("Job lease expired or belongs to another worker")
    if row["action"] == "investigate":
        result = investigate_case(connection, row["case_id"])
    else:
        result = _execute(connection, row["case_id"], row["operation_id"])
    now = clock(connection)
    if row["lease_until"] <= now:
        raise LeaseLost("Job expired during work; roll back and reclaim")
    outcome = json.loads(canonical(result))
    connection.execute(
        db.jobs.update()
        .where(db.jobs.c.id == job_id)
        .values(
            status="completed", outcome=outcome, lease_until=None, error_kind=None, updated_at=now
        )
    )
    return outcome


def fail(connection, job_id, token, error_kind):
    now = clock(connection)
    connection.execute(
        db.jobs.update()
        .where(
            sa.and_(
                db.jobs.c.id == job_id,
                db.jobs.c.status == "running",
                db.jobs.c.token == token,
                db.jobs.c.lease_until > now,
            )
        )
        .values(status="failed", error_kind=error_kind, lease_until=None, updated_at=now)
    )

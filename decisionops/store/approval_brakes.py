"""Read the ledger of automatic approvals and pause the policy when a cap is reached."""

from datetime import timedelta
import uuid

import sqlalchemy as sa

from decisionops.domain.brakes import SYSTEM_PREFIX, WINDOW, reason_for
from decisionops.store import schema as db


def customer_key(connection, order_id):
    """The customer an order belongs to, or its normalised contact email for a guest."""
    from decisionops.domain.repeat_claims import normalise_email

    owner = connection.scalar(
        sa.select(db.customer_orders.c.customer_id).where(db.customer_orders.c.order_id == order_id)
    )
    if owner:
        return "customer:" + owner
    email = normalise_email(
        connection.scalar(sa.select(db.orders.c.contact_email).where(db.orders.c.id == order_id))
    )
    return "guest:" + email if email else None


def usage(connection, store_id, key, now, case_id=None):
    """Last 24 hours. `case_id`'s own earlier approval is left out: a new one replaces it."""
    ledger = db.policy_approval_ledger
    since = now - WINDOW
    recent = [ledger.c.store_id == store_id, ledger.c.created_at > since]
    if case_id:
        recent.append(
            ~ledger.c.review_id.in_(
                sa.select(db.reviews.c.id).where(db.reviews.c.case_id == case_id)
            )
        )
    count, total = connection.execute(
        sa.select(sa.func.count(), sa.func.coalesce(sa.func.sum(ledger.c.amount_minor), 0)).where(
            *recent, ledger.c.status == "active"
        )
    ).one()
    undone = connection.scalar(
        sa.select(sa.func.count()).where(*recent, ledger.c.status == "undone")
    )
    customer = (
        connection.scalar(
            sa.select(sa.func.count()).where(
                *recent, ledger.c.status == "active", ledger.c.customer_key == key
            )
        )
        if key
        else 0
    )
    hour_ago = now - timedelta(hours=1)
    made = [ledger.c.store_id == store_id, ledger.c.status.in_(("active", "undone"))]
    if case_id:
        made.append(
            ~ledger.c.review_id.in_(
                sa.select(db.reviews.c.id).where(db.reviews.c.case_id == case_id)
            )
        )
    hour_count = connection.scalar(
        sa.select(sa.func.count()).where(*made, ledger.c.created_at > hour_ago)
    )
    earlier = connection.scalar(
        sa.select(sa.func.count()).where(
            *made, ledger.c.created_at > now - timedelta(days=7), ledger.c.created_at <= hour_ago
        )
    )
    return {
        "count": count,
        "total_minor": int(total),
        "undone": undone,
        "customer_count": customer,
        "hour_count": hour_count,
        "week_hourly_avg": earlier / (7 * 24 - 1),
    }


def record_approval(connection, store_id, case_id, review_id, key, amount_minor, now):
    """Count one automatic approval. A new approval for a case replaces its earlier one."""
    ledger = db.policy_approval_ledger
    connection.execute(
        ledger.update()
        .where(
            ledger.c.status == "active",
            ledger.c.review_id.in_(
                sa.select(db.reviews.c.id).where(db.reviews.c.case_id == case_id)
            ),
        )
        .values(status="cancelled", closed_at=now)
    )
    connection.execute(
        ledger.insert().values(
            review_id=review_id,
            store_id=store_id,
            customer_key=key,
            amount_minor=amount_minor,
            created_at=now,
        )
    )


def close(connection, review_id, status, now):
    """Stop counting an approval: 'undone' (staff reversed it) or 'cancelled' (other reasons)."""
    ledger = db.policy_approval_ledger
    connection.execute(
        ledger.update()
        .where(ledger.c.review_id == review_id, ledger.c.status == "active")
        .values(status=status, closed_at=now)
    )


def pause(connection, store_id, policy, reason, details, now):
    """Lower the policy On to Shadow as an audited, immutable new version, and tell the approver."""
    if policy["mode"] != "on":
        raise ValueError("Only an active policy can be paused")
    version = policy["version"] + 1
    connection.execute(
        db.approval_policy_versions.insert().values(
            store_id=store_id,
            version=version,
            mode="shadow",
            rules=policy["rules"],
            actor=SYSTEM_PREFIX + reason,
            activation={
                "override_reason": None,
                "blockers": [],
                "brake": {"reason": reason, **details},
            },
            created_at=now,
        )
    )
    approver = connection.scalar(
        sa.select(db.approval_policy_versions.c.actor).where(
            db.approval_policy_versions.c.store_id == store_id,
            db.approval_policy_versions.c.version == policy["version"],
        )
    )
    # The version that was On names who switched it on; if that was itself a system pause,
    # the notice goes to the last human who changed the policy.
    if approver.startswith("system:"):
        approver = connection.scalar(
            sa.select(db.approval_policy_versions.c.actor)
            .where(
                db.approval_policy_versions.c.store_id == store_id,
                ~db.approval_policy_versions.c.actor.startswith("system:"),
            )
            .order_by(db.approval_policy_versions.c.version.desc())
            .limit(1)
        )
    connection.execute(
        db.staff_notices.insert().values(
            id="NOTICE-" + uuid.uuid4().hex,
            store_id=store_id,
            recipient=approver or "manager",
            kind="approval_policy_paused",
            details={
                "reason": reason,
                "from_version": policy["version"],
                "version": version,
                **details,
            },
            created_at=now,
        )
    )
    return version


def notices(connection, store_id, limit=10):
    rows = connection.execute(
        sa.select(db.staff_notices)
        .where(db.staff_notices.c.store_id == store_id)
        .order_by(db.staff_notices.c.created_at.desc())
        .limit(limit)
    ).mappings()
    return [
        {
            "id": r["id"],
            "kind": r["kind"],
            "details": r["details"],
            "created_at": r["created_at"].isoformat(),
            "seen": r["seen_at"] is not None,
            "recipient": r["recipient"],
        }
        for r in rows
    ]


__all__ = ["usage", "reason_for"]

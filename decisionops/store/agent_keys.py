"""Per-store API keys for agent (MCP) callers: scoped, hashed at rest, revocable, rate-limited.

A key never approves, confirms, executes or sends. Every key may read. A manager can also
enable the investigate scope, which lets the key start investigations and prepare batches as a
delegated action (audited as `mcp:<key id>`), up to a daily cap. Beyond the cap a request waits
for a person.
"""

import hashlib
import secrets
import uuid
from datetime import timedelta

import sqlalchemy as sa

from decisionops.domain.cases import clock
from decisionops.store import schema as db

PREFIX = "dok_"
DAILY_DEFAULT = 10
PER_MINUTE_DEFAULT = 60


class KeyRefused(ValueError):
    """The key is unknown, revoked, or lacks the scope."""


class RateLimited(KeyRefused):
    """Too many calls in the last minute."""


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def actor(key):
    return "mcp:" + key["id"]


def issue(
    c,
    store,
    label,
    created_by,
    *,
    can_investigate=False,
    daily_investigations=DAILY_DEFAULT,
    calls_per_minute=PER_MINUTE_DEFAULT,
    now=None,
):
    label = (label or "").strip()
    if not 1 <= len(label) <= 80:
        raise ValueError("Give the key a label of 1 to 80 characters")
    if not 0 <= daily_investigations <= 1000 or not 1 <= calls_per_minute <= 6000:
        raise ValueError("Caps are out of range")
    key_id = "KEY-" + secrets.token_hex(4)
    secret = PREFIX + secrets.token_urlsafe(32)
    c.execute(
        db.agent_keys.insert().values(
            id=key_id,
            store_id=store,
            label=label,
            key_hash=digest(secret),
            can_investigate=bool(can_investigate),
            daily_investigations=daily_investigations,
            calls_per_minute=calls_per_minute,
            created_by=created_by,
            created_at=clock(c, now),
        )
    )
    # The secret is shown once. Only its hash is stored.
    return {
        "id": key_id,
        "secret": secret,
        "label": label,
        "can_investigate": bool(can_investigate),
    }


def _public(row):
    return {
        "id": row["id"],
        "label": row["label"],
        "scopes": ["read", "investigate"] if row["can_investigate"] else ["read"],
        "daily_investigations": row["daily_investigations"],
        "calls_per_minute": row["calls_per_minute"],
        "created_by": row["created_by"],
        "created_at": row["created_at"].isoformat(),
        "revoked_at": row["revoked_at"] and row["revoked_at"].isoformat(),
    }


def listing(c, store):
    rows = (
        c.execute(
            sa.select(db.agent_keys)
            .where(db.agent_keys.c.store_id == store)
            .order_by(db.agent_keys.c.created_at)
        )
        .mappings()
        .all()
    )
    return [_public(row) for row in rows]


def revoke(c, store, key_id, by, now=None):
    done = c.execute(
        db.agent_keys.update()
        .where(
            db.agent_keys.c.id == key_id,
            db.agent_keys.c.store_id == store,
            db.agent_keys.c.revoked_at.is_(None),
        )
        .values(revoked_at=clock(c, now), revoked_by=by)
    )
    if done.rowcount != 1:
        raise KeyRefused("No such active key")


def set_scope(c, store, key_id, *, can_investigate, daily_investigations=None):
    values = {"can_investigate": bool(can_investigate)}
    if daily_investigations is not None:
        if not 0 <= daily_investigations <= 1000:
            raise ValueError("Caps are out of range")
        values["daily_investigations"] = daily_investigations
    done = c.execute(
        db.agent_keys.update()
        .where(
            db.agent_keys.c.id == key_id,
            db.agent_keys.c.store_id == store,
            db.agent_keys.c.revoked_at.is_(None),
        )
        .values(**values)
    )
    if done.rowcount != 1:
        raise KeyRefused("No such active key")


def authenticate(c, secret):
    """The active key for a presented secret, or None."""
    if not isinstance(secret, str) or not secret.startswith(PREFIX) or len(secret) > 200:
        return None
    return (
        c.execute(
            sa.select(db.agent_keys).where(
                db.agent_keys.c.key_hash == digest(secret), db.agent_keys.c.revoked_at.is_(None)
            )
        )
        .mappings()
        .one_or_none()
    )


def current(c, key_id):
    """Re-read the key: scope and revocation take effect on the next call."""
    return (
        c.execute(
            sa.select(db.agent_keys).where(
                db.agent_keys.c.id == key_id, db.agent_keys.c.revoked_at.is_(None)
            )
        )
        .mappings()
        .one_or_none()
    )


def check_rate(c, key, now=None):
    moment = clock(c, now)
    recent = c.scalar(
        sa.select(sa.func.count())
        .select_from(db.agent_key_calls)
        .where(
            db.agent_key_calls.c.key_id == key["id"],
            db.agent_key_calls.c.created_at > moment - timedelta(seconds=60),
        )
    )
    if recent >= key["calls_per_minute"]:
        raise RateLimited("Too many calls for this key, wait a minute")


def investigations_today(c, key_id, now=None):
    moment = clock(c, now)
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return (
        c.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(db.agent_key_calls.c.units), 0)).where(
                db.agent_key_calls.c.key_id == key_id,
                db.agent_key_calls.c.outcome == "ok",
                db.agent_key_calls.c.created_at >= start,
            )
        )
        or 0
    )


def record(c, key, tool, outcome, units=0, now=None):
    c.execute(
        db.agent_key_calls.insert().values(
            id=uuid.uuid4().hex,
            key_id=key["id"],
            store_id=key["store_id"],
            tool=tool,
            outcome=outcome,
            units=units,
            created_at=clock(c, now),
        )
    )

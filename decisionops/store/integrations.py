"""Signed intake keys, per-store integration settings, idempotency, and the webhook outbox (M17-B).

A helpdesk or carrier signs each request with a per-key secret. The secret is derived from a
master secret and the key id, so nothing signing-capable is stored. Webhooks to the store are
signed the same way with a per-store secret. Events leave through an outbox, so a crash or a
slow receiver loses nothing and a retry never double-sends the same event.
"""

import hashlib
import hmac
import os
import secrets
import uuid
from datetime import timedelta

import sqlalchemy as sa

from decisionops.domain.cases import clock
from decisionops.net import safe_http
from decisionops.store import schema as db

WINDOW = timedelta(minutes=5)
SIGNATURE_VERSION = "v1"
MAX_ATTEMPTS = 8
BACKOFF = (30, 120, 600, 1800, 3600, 7200, 14400)  # seconds after attempt 1..7
EVENTS = (
    "case.opened",
    "case.needs_triage",
    "proposal.ready",
    "case.resolved",
    "customer_reply.drafted",
)


class SignatureRefused(ValueError):
    """The request is not signed correctly. `reason` is stable; the message leaks nothing."""

    def __init__(self, reason):
        super().__init__("Request signature is not valid")
        self.reason = reason


def master():
    value = os.environ.get("COMMERCE_INTEGRATION_SECRET", "")
    if len(value) < 32 or not value.isascii():
        raise SignatureRefused("not_configured")
    return value.encode()


def _derive(purpose, identity):
    return hmac.new(master(), f"{purpose}:{identity}".encode(), hashlib.sha256).hexdigest()


def intake_secret(key_id):
    return _derive("intake", key_id)


def webhook_secret(store):
    return _derive("webhook", store)


def sign(secret, timestamp, body):
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"{SIGNATURE_VERSION}={digest.hexdigest()}"


def issue_intake_key(c, store, label, by, now=None):
    label = (label or "").strip()
    if not 1 <= len(label) <= 80:
        raise ValueError("Give the key a label of 1 to 80 characters")
    key_id = "ik_" + secrets.token_hex(6)
    c.execute(
        db.intake_keys.insert().values(
            id=key_id, store_id=store, label=label, created_by=by, created_at=clock(c, now)
        )
    )
    return {"id": key_id, "label": label, "signing_secret": intake_secret(key_id)}


def list_intake_keys(c, store):
    rows = c.execute(
        sa.select(db.intake_keys)
        .where(db.intake_keys.c.store_id == store)
        .order_by(db.intake_keys.c.created_at)
    ).mappings()
    return [
        {
            "id": r["id"],
            "label": r["label"],
            "created_by": r["created_by"],
            "created_at": r["created_at"].isoformat(),
            "revoked_at": r["revoked_at"] and r["revoked_at"].isoformat(),
        }
        for r in rows
    ]


def revoke_intake_key(c, store, key_id, by, now=None):
    done = c.execute(
        db.intake_keys.update()
        .where(
            db.intake_keys.c.id == key_id,
            db.intake_keys.c.store_id == store,
            db.intake_keys.c.revoked_at.is_(None),
        )
        .values(revoked_at=clock(c, now), revoked_by=by)
    )
    if done.rowcount != 1:
        raise LookupError("No such active key")


def verify(c, key_id, timestamp, signature, body, now=None):
    """The active key row for a correctly signed, fresh request."""
    key = (
        c.execute(
            sa.select(db.intake_keys).where(
                db.intake_keys.c.id == (key_id or ""), db.intake_keys.c.revoked_at.is_(None)
            )
        )
        .mappings()
        .one_or_none()
    )
    if key is None:
        raise SignatureRefused("unknown_key")
    try:
        moment = clock(c, now)
        sent = moment.fromtimestamp(int(timestamp), moment.tzinfo)
    except (TypeError, ValueError, OverflowError):
        raise SignatureRefused("bad_timestamp") from None
    if abs(moment - sent) > WINDOW:
        raise SignatureRefused("stale_timestamp")
    expected = sign(intake_secret(key["id"]), timestamp, body)
    if not hmac.compare_digest((signature or "").encode(), expected.encode()):
        raise SignatureRefused("bad_signature")
    return key


def settings(c, store):
    row = (
        c.execute(sa.select(db.store_integrations).where(db.store_integrations.c.store_id == store))
        .mappings()
        .one_or_none()
    )
    return {
        "webhook_url": row["webhook_url"] if row else None,
        "webhook_since": row["webhook_since"] if row else None,
        "auto_investigate": bool(row and row["auto_investigate"]),
        "auto_daily_cap": row["auto_daily_cap"] if row else 10,
    }


def save_settings(c, store, by, *, webhook_url, auto_investigate, auto_daily_cap, now=None):
    if webhook_url is not None:
        safe_http.validate_url(webhook_url, webhook=True)
    moment = clock(c, now)
    before = settings(c, store)
    since = before["webhook_since"] if before["webhook_url"] else None
    values = {
        "webhook_url": webhook_url,
        "webhook_since": (since or moment) if webhook_url else None,
        "auto_investigate": bool(auto_investigate),
        "auto_daily_cap": auto_daily_cap,
        "updated_by": by,
        "updated_at": moment,
    }
    c.execute(
        sa.dialects.postgresql.insert(db.store_integrations)
        .values(store_id=store, **values)
        .on_conflict_do_update(index_elements=["store_id"], set_=values)
    )
    return {**settings(c, store), "webhook_secret": webhook_secret(store) if webhook_url else None}


def recent_deliveries(c, store, limit=10):
    """The newest webhook events with their delivery state. The payload (it may hold an approval
    link) is never returned."""
    rows = c.execute(
        sa.select(db.webhook_outbox)
        .where(db.webhook_outbox.c.store_id == store)
        .order_by(db.webhook_outbox.c.created_at.desc())
        .limit(limit)
    ).mappings()
    return [
        {
            "id": r["id"],
            "event": r["event"],
            "status": r["status"],
            "attempts": r["attempts"],
            "max_attempts": MAX_ATTEMPTS,
            "last_error": r["last_error"],
            "created_at": r["created_at"].isoformat(),
            "delivered_at": r["delivered_at"] and r["delivered_at"].isoformat(),
            "next_attempt_at": r["status"] == "pending"
            and r["attempts"]
            and r["next_attempt_at"].isoformat()
            or None,
        }
        for r in rows
    ]


def public_settings(c, store):
    current = settings(c, store)
    current.pop("webhook_since")
    return {**current, "webhook_secret": webhook_secret(store) if current["webhook_url"] else None}


# --- idempotency -----------------------------------------------------------------


def seen(c, store, event_id, body_hash):
    """The stored result of an earlier identical event, None for a new one."""
    row = (
        c.execute(
            sa.select(db.intake_events).where(
                db.intake_events.c.store_id == store, db.intake_events.c.event_id == event_id
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    if row["body_hash"] != body_hash:
        raise ValueError("This event id was already used with different content")
    return row["result"]


def remember(c, store, event_id, kind, key_id, body_hash, result, *, auto=False, now=None):
    c.execute(
        db.intake_events.insert().values(
            store_id=store,
            event_id=event_id,
            kind=kind,
            key_id=key_id,
            body_hash=body_hash,
            result=result,
            auto_investigated=auto,
            created_at=clock(c, now),
        )
    )


def auto_started_today(c, store, now=None):
    moment = clock(c, now)
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return c.scalar(
        sa.select(sa.func.count())
        .select_from(db.intake_events)
        .where(
            db.intake_events.c.store_id == store,
            db.intake_events.c.auto_investigated.is_(True),
            db.intake_events.c.created_at >= start,
        )
    )


# --- outbox ----------------------------------------------------------------------


def emit(c, store, event, dedupe_key, payload, now=None):
    """Queue one event once. Returns True when it was new."""
    assert event in EVENTS
    moment = clock(c, now)
    done = c.execute(
        sa.dialects.postgresql.insert(db.webhook_outbox)
        .values(
            id=uuid.uuid4().hex,
            store_id=store,
            event=event,
            dedupe_key=dedupe_key[:200],
            payload=payload,
            next_attempt_at=moment,
            created_at=moment,
        )
        .on_conflict_do_nothing()
    )
    return done.rowcount == 1

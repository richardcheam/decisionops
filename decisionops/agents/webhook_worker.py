"""Outbound webhooks (M17-B): turn case state into events, and deliver them with retries.

The worker scans each store that configured a webhook URL and queues `case.opened`,
`proposal.ready`, `case.resolved` and `customer_reply.drafted` once each (the outbox is keyed so a
crash or a rerun never duplicates one). Delivery signs the body with the store's webhook secret,
goes through the SSRF guard, never follows a redirect, and retries with backoff. A
`proposal.ready` event carries a fresh one-time approval link made at send time, and is dropped
if the proposal was replaced or decided meanwhile.
"""

import json
import socket
import time
from datetime import timedelta

import sqlalchemy as sa

from decisionops.domain.cases import clock
from decisionops.net import safe_http
from decisionops.store import approval_links, integrations
from decisionops.store import schema as db


def _short(number):
    return number.lstrip("#") if number else number


def scan_store(c, store, since, now=None, limit=200):
    """Queue events for cases changed since the webhook was configured."""
    cases, orders = db.cases, db.orders
    rows = (
        c.execute(
            sa.select(
                cases.c.id,
                cases.c.status,
                cases.c.generation,
                cases.c.proposal_id,
                cases.c.created_at,
                cases.c.updated_at,
                orders.c.display_number,
            )
            .join(orders, orders.c.id == cases.c.order_id)
            .where(orders.c.store_id == store, cases.c.updated_at >= since)
            .order_by(cases.c.updated_at.desc())
            .limit(limit)
        )
        .mappings()
        .all()
    )
    queued = 0
    for row in rows:
        order = _short(row["display_number"])
        base = {"case_id": row["id"], "order": order}
        if row["created_at"] >= since:
            queued += integrations.emit(
                c, store, "case.opened", row["id"], {**base, "source": "sweep_or_intake"}, now
            )
        if row["status"] == "awaiting_review" and row["proposal_id"]:
            digest = c.scalar(
                sa.select(db.proposals.c.content_hash).where(
                    db.proposals.c.id == row["proposal_id"]
                )
            )
            queued += integrations.emit(
                c,
                store,
                "proposal.ready",
                f"{row['proposal_id']}:{digest}",
                {
                    **base,
                    "proposal_id": row["proposal_id"],
                    "content_hash": digest,
                    "generation": row["generation"],
                },
                now,
            )
            queued += _reply_drafted(c, store, row["id"], base, now)
        if row["status"] == "executed":
            queued += integrations.emit(
                c, store, "case.resolved", row["id"], {**base, "outcome": "executed"}, now
            )
    return queued


def _reply_drafted(c, store, case_id, base, now):
    from decisionops.chat import copilot

    drafts = copilot.reply_drafts(c, store, [case_id])
    count = 0
    for draft in drafts:
        import hashlib

        digest = hashlib.sha256(draft["text"].encode()).hexdigest()[:24]
        count += integrations.emit(
            c,
            store,
            "customer_reply.drafted",
            f"{case_id}:{digest}",
            {**base, "text": draft["text"], "source": draft["source"]},
            now,
        )
    return count


def _body(c, row, store):
    data = dict(row["payload"])
    if row["event"] == "proposal.ready":
        case = (
            c.execute(sa.select(db.cases).where(db.cases.c.id == data["case_id"])).mappings().one()
        )
        if (
            case["status"] != "awaiting_review"
            or case["proposal_id"] != data["proposal_id"]
            or case["generation"] != data["generation"]
        ):
            return None  # superseded or decided: nothing to approve any more
        try:
            from decisionops.mcp.agent import approval_url

            data["approval_link"] = approval_url(
                approval_links.mint(
                    c,
                    store,
                    data["case_id"],
                    "proposal",
                    data["content_hash"],
                    generation=data["generation"],
                    proposal_id=data["proposal_id"],
                    by="webhook:" + store,
                )
            )
        except approval_links.LinkRefused:
            data["approval_link"] = None
    return {
        "id": row["id"],
        "event": row["event"],
        "store": store,
        "occurred_at": row["created_at"].isoformat(),
        "data": data,
    }


def deliver_due(engine, *, resolver=None, transport=None, now=None, limit=20):
    """Send what is due. Returns {'delivered': n, 'retry': n, 'failed': n, 'skipped': n}."""
    resolver = resolver or socket.getaddrinfo
    result = {"delivered": 0, "retry": 0, "failed": 0, "skipped": 0}
    with engine.begin() as c:
        moment = clock(c, now)
        due = (
            c.execute(
                sa.select(db.webhook_outbox)
                .where(
                    db.webhook_outbox.c.status == "pending",
                    db.webhook_outbox.c.next_attempt_at <= moment,
                )
                .order_by(db.webhook_outbox.c.next_attempt_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            .mappings()
            .all()
        )
        for row in due:
            store = row["store_id"]
            config = integrations.settings(c, store)
            url = config["webhook_url"]
            error, delivered = None, False
            body = _body(c, row, store) if url else None
            if not url or body is None:
                c.execute(
                    db.webhook_outbox.update()
                    .where(db.webhook_outbox.c.id == row["id"])
                    .values(
                        status="delivered",
                        delivered_at=moment,
                        last_error="no webhook configured" if not url else "superseded",
                    )
                )
                result["skipped"] += 1
                continue
            raw = json.dumps(body, sort_keys=True, default=str).encode()
            stamp = str(int(time.time() if now is None else now.timestamp()))
            headers = {
                "X-DecisionOps-Event": row["event"],
                "X-DecisionOps-Delivery": row["id"],
                "X-DecisionOps-Timestamp": stamp,
                "X-DecisionOps-Signature": integrations.sign(
                    integrations.webhook_secret(store), stamp, raw
                ),
            }
            try:
                status = safe_http.post_json(
                    url, raw, headers, resolver=resolver, transport=transport
                )
                delivered = 200 <= status < 300
                if not delivered:
                    error = f"receiver answered {status}"
            except safe_http.UnsafeUrl as problem:
                error = str(problem)[:200]
            attempts = row["attempts"] + 1
            if delivered:
                values = {"status": "delivered", "delivered_at": moment, "attempts": attempts}
                result["delivered"] += 1
            elif attempts >= integrations.MAX_ATTEMPTS:
                values = {"status": "failed", "attempts": attempts, "last_error": error}
                result["failed"] += 1
            else:
                wait = integrations.BACKOFF[min(attempts - 1, len(integrations.BACKOFF) - 1)]
                values = {
                    "attempts": attempts,
                    "last_error": error,
                    "next_attempt_at": moment + timedelta(seconds=wait),
                }
                result["retry"] += 1
            c.execute(
                db.webhook_outbox.update()
                .where(db.webhook_outbox.c.id == row["id"])
                .values(**values)
            )
    return result


def work_once(engine, *, resolver=None, transport=None, now=None):
    with engine.begin() as c:
        stores = c.execute(
            sa.select(
                db.store_integrations.c.store_id, db.store_integrations.c.webhook_since
            ).where(db.store_integrations.c.webhook_url.is_not(None))
        ).all()
    for store, since in stores:
        with engine.begin() as c:
            scan_store(c, store, since, now)
    return deliver_due(engine, resolver=resolver, transport=transport, now=now)


def main():  # pragma: no cover - the service loop
    import os
    import sys
    import traceback

    from decisionops.net.safe_http import refuse_local_receiver_in_public
    from decisionops.store.database import database_engine

    refuse_local_receiver_in_public()
    engine = database_engine()
    pause = max(1.0, float(os.environ.get("COMMERCE_WEBHOOK_POLL_SECONDS", "5")))
    while True:
        try:
            work_once(engine)
        except Exception:  # noqa: BLE001  keep the loop alive; the outbox retries
            traceback.print_exc(file=sys.stderr)
        time.sleep(pause)


if __name__ == "__main__":  # pragma: no cover
    main()

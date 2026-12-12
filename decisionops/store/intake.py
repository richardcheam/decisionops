"""Events from a helpdesk or carrier, applied exactly like the customer site and the sweep (M17-B).

A customer message opens or updates a case only when it is a clear non-receipt report, by the
same rules as the customer site. Photos are untrusted: they are fetched by the caller through the
SSRF guard and then go through the same image checks as an upload. Carrier events feed the
sweep through the existing idempotent ingest.
"""

import hashlib
import json
from datetime import datetime

import sqlalchemy as sa

from decisionops.chat import helpdesk
from decisionops.chat.actions import resolve_order_references
from decisionops.domain import evidence_images as images
from decisionops.domain.cases import clock, event, lock_case
from decisionops.domain.repeat_claims import normalise_email
from decisionops.store import delivery, integrations
from decisionops.store import schema as db


class IntakeRefused(ValueError):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


def body_hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _order(c, store, order, email):
    if order:
        found, unknown = resolve_order_references(c, store, order)
        if unknown or len(found) != 1:
            raise IntakeRefused(404, "order_not_found", "No such order in this store")
        order_id = found[0]
    else:
        wanted = normalise_email(email)
        if not wanted:
            raise IntakeRefused(422, "order_or_email", "Give an order number or a contact email")
        candidates = [
            row
            for row in c.execute(
                sa.select(db.orders.c.id, db.orders.c.contact_email).where(
                    db.orders.c.store_id == store, db.orders.c.contact_email.is_not(None)
                )
            ).all()
            if normalise_email(row[1]) == wanted
        ]
        if not candidates:
            raise IntakeRefused(404, "order_not_found", "No order for that email")
        if len(candidates) > 1:
            raise IntakeRefused(
                409, "ambiguous_order", "Several orders match; send the order number"
            )
        order_id = candidates[0][0]
    stored = c.scalar(sa.select(db.orders.c.contact_email).where(db.orders.c.id == order_id))
    if order and email and stored and normalise_email(stored) != normalise_email(email):
        raise IntakeRefused(409, "email_mismatch", "The email does not match this order")
    return order_id


def _parcel(c, store, order_id, shipment_id):
    rows = (
        c.execute(
            sa.select(db.delivery_parcels.c.shipment_id).where(
                db.delivery_parcels.c.store_id == store, db.delivery_parcels.c.order_id == order_id
            )
        )
        .scalars()
        .all()
    )
    if shipment_id:
        if shipment_id not in rows:
            raise IntakeRefused(404, "parcel_not_found", "No such parcel on this order")
        return shipment_id
    if len(rows) != 1:
        raise IntakeRefused(
            409,
            "ambiguous_parcel" if rows else "parcel_not_found",
            "Send the shipment id: this order has no single parcel",
        )
    return rows[0]


def receive_message(c, engine, store, key, body, digest, photos, *, mode, model_name, now=None):
    """Returns the result dict. `photos` is a list of (kind, bytes | None, error | None).

    Nothing is silently dropped: a clear report or claim opens or updates a case, anything
    ambiguous opens a case that needs triage, and only a message with no delivery content at all
    is declined, with a machine-readable reason.
    """
    prior = integrations.seen(c, store, body["event_id"], digest)
    if prior is not None:
        return {**prior, "replayed": True}
    text = body["text"]
    verdict = helpdesk.classify(text)
    order_id = _order(c, store, body.get("order"), body.get("contact_email"))
    display = c.scalar(sa.select(db.orders.c.display_number).where(db.orders.c.id == order_id))
    if verdict.kind == "declined":
        result = {
            "status": "declined",
            "reason": "not_a_delivery_issue",
            "topic": verdict.topic,
            "case_id": None,
            "order": display,
            "photos": [{"status": "not_processed", "kind": k} for k, _, _ in photos],
            "message": "No delivery problem was found in this message, so no case was opened.",
            "replayed": False,
        }
        integrations.remember(
            c, store, body["event_id"], "message", key["id"], digest, result, now=now
        )
        return result
    shipment_id = _parcel(c, store, order_id, body.get("shipment_id"))
    link = c.execute(
        sa.select(db.delivery_case_links.c.case_id).where(
            db.delivery_case_links.c.store_id == store,
            db.delivery_case_links.c.shipment_id == shipment_id,
        )
    ).scalar_one_or_none()
    details = {"message": text, "source": "helpdesk", "key_id": key["id"]}
    case_id, closed, triage = link, False, False
    if verdict.kind == "not_received":
        delivery.report_nonreceipt(c, store, shipment_id, now)
        case_id = _link(c, store, shipment_id)
        status = "case_updated" if link else "case_opened"
        event(c, case_id, "customer_report_received", details, clock(c, now))
    else:
        overdue_late = False
        if verdict.claim_type == "very_late":
            delivery.scan(c, store, now)
            case_id = _link(c, store, shipment_id, required=False)
            overdue_late = bool(
                case_id
                and c.scalar(
                    sa.select(db.delivery_triggers.c.active).where(
                        db.delivery_triggers.c.store_id == store,
                        db.delivery_triggers.c.shipment_id == shipment_id,
                        db.delivery_triggers.c.kind == "overdue",
                    )
                )
            )
        if overdue_late:
            status = "case_updated" if link else "case_opened"
            event(
                c,
                case_id,
                "customer_claim_received",
                {
                    **details,
                    "claim_type": "very_late",
                    "deadline": verdict.deadline,
                    "urgent": verdict.urgent,
                },
                clock(c, now),
            )
        else:
            closed = bool(
                link
                and c.scalar(sa.select(db.cases.c.status).where(db.cases.c.id == link))
                in ("executed", "rejected", "escalated")
            )
            if not closed:
                delivery.record_claim(
                    c,
                    store,
                    shipment_id,
                    verdict.claim_type,
                    text,
                    source="helpdesk",
                    deadline_text=verdict.deadline,
                    urgent=verdict.urgent,
                    now=now,
                )
                case_id = _link(c, store, shipment_id)
            status, triage = "needs_triage", True
            event(
                c,
                case_id,
                "customer_claim_received",
                {
                    **details,
                    "claim_type": verdict.claim_type,
                    "signals": list(verdict.signals),
                    "deadline": verdict.deadline,
                    "urgent": verdict.urgent,
                    "needs_triage": True,
                },
                clock(c, now),
            )
    results = []
    lock_case(c, case_id)
    for kind, data, error in photos:
        if error or data is None:
            results.append({"status": "rejected", "kind": kind, "reason": error})
            continue
        try:
            image = images.add_image(
                c,
                store,
                case_id,
                "customer_photo",
                kind,
                data,
                customer_id="helpdesk",
                case_id=case_id,
                now=clock(c, now),
            )
            results.append({"status": "stored", "kind": kind, "image": image})
        except images.ImageRejected as problem:
            results.append({"status": "rejected", "kind": kind, "reason": str(problem)})
    # Only a clear missing-parcel report may start work by itself, and only if a manager allowed it.
    auto = verdict.kind == "not_received" and _maybe_investigate(
        c, engine, store, key, case_id, text, body["event_id"], mode, model_name, now
    )
    if status in ("case_opened", "case_updated"):
        integrations.emit(
            c,
            store,
            "case.opened",
            case_id,
            {
                "case_id": case_id,
                "order": display,
                "shipment_id": shipment_id,
                "source": "helpdesk",
            },
            now,
        )
    if triage:
        integrations.emit(
            c,
            store,
            "case.needs_triage",
            f"{case_id}:{body['event_id']}",
            {
                "case_id": case_id,
                "order": display,
                "shipment_id": shipment_id,
                "claim_type": verdict.claim_type,
                "urgent": verdict.urgent,
                "deadline": verdict.deadline,
                "closed_case": closed,
                "photos": sum(r["status"] == "stored" for r in results),
            },
            now,
        )
    claim = verdict.claim_type
    result = {
        "status": status,
        "claim_type": claim,
        "case_id": case_id,
        "order": display,
        "shipment_id": shipment_id,
        "urgent": verdict.urgent,
        "deadline": verdict.deadline,
        "closed_case": closed,
        "photos": results,
        "photo_suggested": claim in ("damaged", "wrong_item", "missing_item") and not results,
        "investigation": "started" if auto else "waiting_for_a_person",
        "message": None,
        "replayed": False,
    }
    integrations.remember(
        c, store, body["event_id"], "message", key["id"], digest, result, auto=auto, now=now
    )
    return result


def _link(c, store, shipment_id, required=True):
    query = sa.select(db.delivery_case_links.c.case_id).where(
        db.delivery_case_links.c.store_id == store,
        db.delivery_case_links.c.shipment_id == shipment_id,
    )
    return c.execute(query).scalar_one() if required else c.execute(query).scalar_one_or_none()


def _maybe_investigate(c, engine, store, key, case_id, text, event_id, mode, model_name, now):
    """Webhook auto-investigation: a per-store setting, off by default, with a daily cap."""
    from decisionops.agents.investigation_worker import enqueue

    config = integrations.settings(c, store)
    if not config["auto_investigate"]:
        return False
    case = c.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one()
    has_run = c.execute(
        sa.select(db.adaptive_runs.c.id).where(db.adaptive_runs.c.case_id == case_id)
    ).first()
    if has_run or case["status"] not in (
        "open",
        "needs_review",
        "blocked",
        "escalated",
        "rejected",
    ):
        return False
    c.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": "auto:" + store})
    if integrations.auto_started_today(c, store, now) >= config["auto_daily_cap"]:
        return False
    enqueue(
        c,
        engine,
        case_id,
        text,
        "INTAKE-" + event_id,
        case["generation"],
        mode,
        model=model_name,
        actor="webhook:" + key["id"],
    )
    return True


def receive_carrier_event(c, store, key, body, digest, proof, *, now=None):
    """`proof` is (bytes | None, error | None) for a delivered event's photo."""
    prior = integrations.seen(c, store, body["event_id"], digest)
    if prior is not None:
        return {**prior, "replayed": True}
    shipment_id = body["shipment_id"]
    try:
        outcome = delivery.ingest_event(
            c,
            store,
            shipment_id,
            source="intake:" + key["id"],
            external_id=body["event_id"],
            status=body["status"],
            event_at=body["event_at"],
            original=json.loads(json.dumps({"intake": True, "carrier": body.get("carrier")})),
            verified=True,
            now=now,
        )
    except ValueError as problem:
        raise IntakeRefused(422, "event_refused", str(problem)) from None
    stored_proof = None
    if body["status"] == "delivered" and body.get("proof"):
        data, error = proof
        details = body["proof"]
        if error or data is None:
            stored_proof = {"status": "rejected", "reason": error}
        else:
            c.execute(
                sa.dialects.postgresql.insert(db.carrier_proofs)
                .values(
                    id="POD-" + shipment_id,
                    shipment_id=shipment_id,
                    delivered_at=body["event_at"],
                    photo=data,
                    location_label=(details.get("location_label") or None),
                    latitude=details.get("latitude"),
                    longitude=details.get("longitude"),
                )
                .on_conflict_do_nothing()
            )
            stored_proof = {"status": "stored"}
    delivery.scan(c, store, now)
    result = {
        "status": "ingested" if outcome["inserted"] else "duplicate",
        "shipment_id": shipment_id,
        "proof": stored_proof,
        "replayed": False,
    }
    integrations.remember(c, store, body["event_id"], "carrier", key["id"], digest, result, now=now)
    return result


def parse_time(value):
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

"""Store-scoped drafts and exact human filing for the fictional carrier."""

import sqlalchemy as sa

from decisionops.domain.carrier_claims import file_simulated_claim
from decisionops.domain.cases import clock, event, lock_business, lock_case
from decisionops.domain.proposals import document_hash
from decisionops.domain.read_tools import AssessmentRequest, read_assessment
from decisionops.domain.resolution_evidence import resolution_eligibility
from decisionops.store import schema as db
from decisionops.store.delivery import timeline


def _case_order(connection, store_id, case_id):
    return (
        connection.execute(
            sa.select(db.orders, db.cases.c.request, db.cases.c.generation)
            .join(db.cases, db.cases.c.order_id == db.orders.c.id)
            .where(db.cases.c.id == case_id, db.orders.c.store_id == store_id)
        )
        .mappings()
        .one_or_none()
    )


def claim_view(connection, store_id, case_id, now=None):
    order = _case_order(connection, store_id, case_id)
    if order is None:
        raise LookupError("Case not found")
    saved = (
        connection.execute(
            sa.select(db.carrier_claims).where(
                db.carrier_claims.c.case_id == case_id, db.carrier_claims.c.store_id == store_id
            )
        )
        .mappings()
        .one_or_none()
    )
    if saved:
        return {"draft": saved["draft"], "receipt": saved["receipt"]}

    now = clock(connection, now)
    request = AssessmentRequest(**order["request"])
    assessment = read_assessment(connection, request, now)
    evidence = resolution_eligibility(connection, request, assessment, now, case_id=case_id)
    if not evidence or evidence["facts"].get("evidence_conflict") is not False:
        return {"draft": None, "receipt": None}
    facts = evidence["facts"]
    if facts.get("loss_confirmed") is True and facts.get("shipped") is True:
        kind, confirmed = "loss", True
        summary = "The carrier confirmed the parcel was lost."
    elif evidence["claim_type"] == "damaged" and facts.get("damage_photo_verified") is True:
        kind = "damage"
        acknowledgements = {
            row["original"]["carrier_responsible_for_damage"]
            for row in timeline(connection, store_id, request.shipment_id)
            if row["verified"]
            and row["event_at"] <= now
            and row["received_at"] <= now
            and type(row["original"].get("carrier_responsible_for_damage")) is bool
        }
        confirmed = next(iter(acknowledgements)) if len(acknowledgements) == 1 else None
        summary = {
            True: "The carrier confirmed responsibility for the damage.",
            False: "The carrier denied responsibility for the damage.",
            None: "Staff verified a damage photo. Carrier responsibility still needs confirmation.",
        }[confirmed]
    else:
        return {"draft": None, "receipt": None}
    draft = {
        "case_id": case_id,
        "generation": order["generation"],
        "kind": kind,
        "order_number": order["display_number"],
        "shipment_id": request.shipment_id,
        "amount_minor": evidence["item_value_minor"],
        "currency": evidence["currency"],
        "carrier_confirmed": confirmed,
        "summary": summary,
        "evidence_versions": evidence["evidence_versions"],
    }
    return {"draft": {**draft, "content_hash": document_hash(draft)}, "receipt": None}


def file_claim(connection, store_id, case_id, content_hash, actor, *, now=None):
    if not actor or not 1 <= len(actor) <= 128:
        raise ValueError("An authenticated staff member must file the claim")
    if _case_order(connection, store_id, case_id) is None:
        raise LookupError("Case not found")
    case = lock_case(connection, case_id)
    lock_business(connection, AssessmentRequest(**case["request"]))
    now = clock(connection, now)
    view = claim_view(connection, store_id, case_id, now)
    draft = view["draft"]
    if not draft or content_hash != draft["content_hash"]:
        raise ValueError("The claim evidence changed. Review the current draft before filing.")
    if view["receipt"]:
        return view
    reference = "CLAIM-" + content_hash[:24]
    receipt = file_simulated_claim(
        reference,
        claim_type=draft["kind"],
        amount_minor=draft["amount_minor"],
        currency=draft["currency"],
        carrier_confirmed=draft["carrier_confirmed"],
    )
    connection.execute(
        db.carrier_claims.insert().values(
            case_id=case_id,
            store_id=store_id,
            reference=reference,
            draft=draft,
            receipt=receipt,
            actor=actor,
            created_at=now,
        )
    )
    event(
        connection,
        case_id,
        "carrier_claim_filed",
        {"actor": actor, "reference": reference, "status": receipt["status"]},
        now,
    )
    return {"draft": draft, "receipt": receipt}

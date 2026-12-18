"""Cards the Copilot shows: queue, investigation, evidence, proposal, conflict, batch and drafts. Read-only, built by code from records."""

from datetime import datetime, timedelta

import sqlalchemy as sa

from decisionops.chat.staff import authorized_case
from decisionops.domain.cases import clock
from decisionops.domain.policy_reasons import plain as plain_reason
from decisionops.domain.policy_words import agreement_sentence
from decisionops.store import schema as db


REQUIREMENT_LABELS = {
    "paid": "Paid",
    "shipped": "Shipped",
    "loss_confirmed": "Loss confirmed by carrier",
    "quantities_valid": "Quantities valid",
    "no_previous_compensation": "No previous compensation",
    "no_repeat_claimer": "Not a repeat claimer",
    "stock_available": "In stock",
    "policy_permits": "Store policy permits",
}
FIELD_LABELS = {
    "delivered_to": "Delivered to",
    "signature_present": "Signature present",
    "location_type": "Location",
    "problem_stated": "Problem stated",
    "delivered_date": "Delivery date",
    "address_text": "Address read from the photo",
    "address_check": "Address against the order",
    "damage_visible": "Damage visible",
    "item_text": "Item read from the photo",
    "photo": "Photo",
    "location": "Delivery location",
}


def _order(c, case_id):
    return c.scalar(
        sa.select(db.orders.c.display_number)
        .join(db.cases, db.cases.c.order_id == db.orders.c.id)
        .where(db.cases.c.id == case_id)
    )


def _policy_topic(c, case_id, french):
    """Words for what this case is about, written by code from its shipment record."""
    status = c.scalar(
        sa.select(db.shipments.c.carrier_status)
        .join(db.cases, db.cases.c.order_id == db.shipments.c.order_id)
        .where(db.cases.c.id == case_id)
        .limit(1)
    )
    if status == "lost":
        return "colis perdu perte confirmée" if french else "lost parcel confirmed loss"
    return "colis commande" if french else "parcel order"


def _short(number):
    return (number or "").lstrip("#")


def _customer(c, store, order_id):
    return c.scalar(
        sa.select(db.customers.c.display_name)
        .join(db.customer_orders, db.customer_orders.c.customer_id == db.customers.c.id)
        .where(db.customer_orders.c.order_id == order_id, db.customers.c.store_id == store)
        .order_by(db.customers.c.id)
        .limit(1)
    )


# --- attention summary -------------------------------------------------------


def _kind(row, overdue):
    if "carrier_conflict" in row["triggers"]:
        return "Evidence conflict"
    if row["carrier_status"] == "lost":
        return "Lost"
    if "nonreceipt" in row["triggers"]:
        return "Not received"
    if "customer_claim" in row["triggers"]:
        return "Needs triage"
    if overdue:
        return "Late"
    return "Other"


def attention_summary(c, store, now=None):
    from decisionops.store.delivery import queue

    rows = queue(c, store, now)
    as_of = clock(c, now)
    orders = dict(
        c.execute(
            sa.select(db.orders.c.id, db.orders.c.display_number).where(
                db.orders.c.store_id == store,
                db.orders.c.id.in_([row["order_id"] for row in rows]),
            )
        )
        .tuples()
        .all()
    )
    created = dict(
        c.execute(
            sa.select(db.cases.c.id, db.cases.c.created_at).where(
                db.cases.c.id.in_([row["case_id"] for row in rows])
            )
        )
        .tuples()
        .all()
    )
    proactive = set(
        c.execute(
            sa.select(db.case_events.c.case_id).where(
                db.case_events.c.case_id.in_([row["case_id"] for row in rows]),
                db.case_events.c.kind == "sweep_detected",
                db.case_events.c.details["before_report"].astext == "true",
            )
        ).scalars()
    )
    cases, groups = [], {}
    for row in rows:
        overdue = datetime.fromisoformat(row["promised_at"]) < as_of
        kind = _kind(row, overdue)
        groups[kind] = groups.get(kind, 0) + 1
        cases.append(
            {
                "case_id": row["case_id"],
                "order": _short(orders.get(row["order_id"])),
                "city": row["city"],
                "kind": kind,
                "status": row["status"].replace("_", " "),
                "detected_before_contact": row["case_id"] in proactive,
                "opened_at": created[row["case_id"]].isoformat(),
            }
        )
    order = ("Lost", "Late", "Not received", "Needs triage", "Evidence conflict", "Other")
    oldest = min(cases, key=lambda case: case["opened_at"], default=None)
    return {
        "type": "attention",
        "total": len(cases),
        "detected_before_contact": len(proactive),
        "groups": [{"label": name, "count": groups[name]} for name in order if name in groups],
        "oldest": oldest and {k: oldest[k] for k in ("case_id", "order", "city", "opened_at")},
        "cases": cases[:12],
    }


# --- the workspace queue: every case a person may need, with one status chip ----

CHIPS = ("Needs you", "Investigating", "Proposal ready", "Waiting", "Resolved")
RESOLVED_DAYS = 7


def _chip(kind, status, running, overdue_only):
    """One chip per case, from records only: the case's state, whether its investigation is running."""
    if status == "executed":
        return "Resolved"
    if running:
        return "Investigating"
    if status in ("awaiting_review", "approved"):
        return "Proposal ready"
    if status == "open" and overdue_only:
        return "Waiting"  # late with nothing reported yet: the parcel is still with the carrier
    return "Needs you"


def _note(kind, row, as_of):
    """The second line of a queue row, built from the case's own records (never written by a model)."""
    if kind == "Late":
        days = max(0, (as_of - datetime.fromisoformat(row["promised_at"])).days)
        return f"{days} day{'s' if days != 1 else ''} past promise"
    return {
        "Lost": "Carrier says lost",
        "Not received": "Customer says not received",
        "Needs triage": "Needs triage",
        "Evidence conflict": "Sources disagree",
    }.get(kind, "Open")


def queue_view(c, store, now=None):
    """Rows for the workspace queue: open cases, and cases resolved in the last week. Read-only."""
    from decisionops.store.delivery import queue

    as_of = clock(c, now)
    rows = queue(c, store, now)
    resolved = (
        c.execute(
            sa.select(
                db.delivery_case_links.c.case_id,
                db.delivery_case_links.c.shipment_id,
                db.cases.c.order_id,
                db.cases.c.status,
                db.delivery_parcels.c.city,
                db.delivery_parcels.c.promised_at,
                db.shipments.c.carrier_status,
            )
            .join(
                db.delivery_parcels,
                db.delivery_parcels.c.shipment_id == db.delivery_case_links.c.shipment_id,
            )
            .join(db.shipments, db.shipments.c.id == db.delivery_case_links.c.shipment_id)
            .join(db.cases, db.cases.c.id == db.delivery_case_links.c.case_id)
            .where(
                db.delivery_case_links.c.store_id == store,
                db.cases.c.status == "executed",
                db.cases.c.updated_at >= as_of - timedelta(days=RESOLVED_DAYS),
            )
        )
        .mappings()
        .all()
    )
    entries = [
        {**row, "triggers": row["triggers"], "promised_at": row["promised_at"]} for row in rows
    ] + [{**row, "triggers": [], "promised_at": row["promised_at"].isoformat()} for row in resolved]
    ids = [row["case_id"] for row in entries]
    orders = [row["order_id"] for row in entries]
    numbers = dict(
        c.execute(
            sa.select(db.orders.c.id, db.orders.c.display_number).where(db.orders.c.id.in_(orders))
        )
        .tuples()
        .all()
    )
    created = dict(
        c.execute(sa.select(db.cases.c.id, db.cases.c.created_at).where(db.cases.c.id.in_(ids)))
        .tuples()
        .all()
    )
    running = set(
        c.execute(
            sa.select(db.adaptive_runs.c.case_id).where(
                db.adaptive_runs.c.case_id.in_(ids), db.adaptive_runs.c.state == "active"
            )
        ).scalars()
    )
    lines = {}
    for order_id, variant, quantity, price in c.execute(
        sa.select(
            db.order_lines.c.order_id,
            db.order_lines.c.variant_id,
            db.order_lines.c.quantity,
            db.order_lines.c.unit_price_minor,
        ).where(db.order_lines.c.order_id.in_(orders))
    ).tuples():
        lines.setdefault(order_id, []).append((variant, quantity, price))
    currency = dict(
        c.execute(sa.select(db.orders.c.id, db.orders.c.currency).where(db.orders.c.id.in_(orders)))
        .tuples()
        .all()
    )
    out = []
    for row in entries:
        overdue = datetime.fromisoformat(row["promised_at"]) < as_of
        kind = _kind(row, overdue)
        status = row["status"]
        only_late = kind == "Late" and "nonreceipt" not in row["triggers"]
        order_lines = lines.get(row["order_id"], [])
        first = order_lines[0] if order_lines else None
        out.append(
            {
                "case_id": row["case_id"],
                "order": _short(numbers.get(row["order_id"])),
                "customer": _customer(c, store, row["order_id"]),
                "city": row["city"],
                "kind": kind,
                "chip": _chip(kind, status, row["case_id"] in running, only_late),
                "note": _note(kind, row, as_of),
                "item": first and first[0].replace("-", " ").capitalize(),
                "amount_minor": sum(q * p for _, q, p in order_lines) if order_lines else None,
                "currency": currency.get(row["order_id"]),
                "opened_at": created[row["case_id"]].isoformat(),
            }
        )
    order = ("Lost", "Late", "Not received", "Needs triage", "Evidence conflict", "Other")
    out.sort(
        key=lambda r: (
            order.index(r["kind"]) if r["kind"] in order else len(order),
            r["chip"] == "Resolved",
            r["order"],
        )
    )
    open_cases = [r for r in out if r["chip"] != "Resolved"]
    groups = {}
    for entry in out:
        groups[entry["kind"]] = groups.get(entry["kind"], 0) + 1
    return {
        "open": len(open_cases),
        "groups": [{"label": name, "count": groups[name]} for name in order if name in groups],
        "cases": out,
    }


# --- one case: steps, evidence, proposal, conflict ---------------------------


def activity(c, case_id):
    """The investigation run as panel steps: who, what, model and recorded duration."""
    from decisionops.agents.investigation_worker import view
    from decisionops.agents.specialists import calls

    run = view(c, case_id, include_policy_citation=True)
    if not run or run.get("historical"):
        return None
    contracts = c.scalar(
        sa.select(db.adaptive_runs.c.contracts).where(db.adaptive_runs.c.id == run["id"])
    )
    model = (contracts or {}).get("specialist_model") or {
        "mock_specialists": "fixture specialists",
        "rules": "rules",
        "simulated_decisions": "simulated decisions",
    }.get(run["mode"], run["mode"])
    case = c.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one()
    spend = _spend(c, case_id)
    steps = [{"who": "Coordinator", "what": "opened the case", "meta": "rules", "state": "done"}]
    for branch in run["specialists"]:
        rows = calls(c, run["id"], branch["name"])
        elapsed = sum(row["elapsed_ms"] or 0 for row in rows)
        tools = len(branch["tools"])
        charged = [spend["steps"][r["id"]] for r in rows if r["id"] in spend["steps"]]
        cost = f" · {_usd(sum(charged))}" if charged else ""
        steps.append(
            {
                "who": branch["name"].capitalize() + " specialist",
                "what": f"{tools} read-only tool{'s' if tools != 1 else ''}",
                "meta": model + (f" · {elapsed / 1000:.1f} s" if elapsed else "") + cost,
                "state": "done" if branch["state"] not in ("pending", "running") else "running",
                "tools": [tool.replace("_", " ") for tool in branch["tools"]],
            }
        )
    facts = run["facts"]
    met = sum(value is True for value in facts.values())
    done = run["state"] != "active"
    if done:
        steps.append(
            {
                "who": "Join",
                "what": f"{met} of {len(facts)} conditions met",
                "meta": "rules",
                "state": "done",
            }
        )
        if run.get("policy_check"):
            citation = run["policy_check"]["citation"]
            steps.append(
                {
                    "who": "Policy lookup",
                    "what": f"§{citation['section']} cited",
                    "meta": "policy index",
                    "state": "done",
                }
            )
        if case["proposal_id"]:
            steps.append(
                {
                    "who": "Proposal",
                    "what": "1 eligible option",
                    "meta": "rules · no model call",
                    "state": "done",
                }
            )
        if case["status"] in ("awaiting_review", "approved"):
            steps.append(
                {
                    "who": "Waiting for you",
                    "what": "approve, then confirm"
                    if case["status"] == "awaiting_review"
                    else "confirm to create",
                    "meta": None,
                    "state": "waiting",
                }
            )
        elif case["status"] in ("needs_review", "blocked"):
            steps.append(
                {
                    "who": "Needs you",
                    "what": "review the evidence",
                    "meta": None,
                    "state": "waiting",
                }
            )
    return {
        "case_id": case_id,
        "order": _short(_order(c, case_id)),
        "state": "running" if not done else "finished",
        "steps": steps,
        # Charged amounts from the spend ledger only. Never estimated.
        "cost_recorded": True,
        "model_calls": spend["calls"],
        "pending_calls": spend["pending"],
        "cost_usd": _usd(spend["nanos"]) if spend["calls"] else None,
    }


# The spend ledger stays in one schema so its cap is shared by every app schema.
LEDGER_SCHEMA = "public"


def _usd(nanos):
    return f"${nanos / 1_000_000_000:.6f}".rstrip("0").rstrip(".") if nanos else "$0"


def _spend(c, case_id):
    """Metered model calls the spend ledger attributes to this case's runs."""
    empty = {"calls": 0, "pending": 0, "nanos": 0, "steps": {}}
    # The ledger lives in the public schema, which an isolated test schema may lack.
    name = f"{LEDGER_SCHEMA}.commerce_public_model_budget"
    if c.scalar(sa.select(sa.func.to_regclass(name))) is None:
        return empty
    ledger = db.public_model_budget.to_metadata(sa.MetaData(), schema=LEDGER_SCHEMA)
    runs = sa.select(db.adaptive_runs.c.id).where(db.adaptive_runs.c.case_id == case_id)
    rows = c.execute(
        sa.select(ledger.c.step, ledger.c.charged_nanos).where(ledger.c.run_id.in_(runs))
    ).all()
    steps = {}
    for step, charged in rows:
        if step and charged is not None:
            steps[step] = steps.get(step, 0) + charged
    return {
        "calls": len(rows),
        "pending": sum(charged is None for _, charged in rows),
        "nanos": sum(charged or 0 for _, charged in rows),
        "steps": steps,
    }


def investigation_card(c, case_id):
    act = activity(c, case_id)
    if act is None:
        return None
    from decisionops.agents.investigation_worker import view

    run = view(c, case_id)
    facts = run["facts"]
    lines = []
    for branch in run["specialists"]:
        tools = ", ".join(tool.replace("_", " ") for tool in branch["tools"]) or "no reads yet"
        lines.append(
            {
                "text": f"{branch['name'].capitalize()} specialist read {tools}",
                "state": "done" if branch["state"] not in ("pending", "running") else "running",
                "parallel": True,
            }
        )
    if act["state"] == "finished":
        lines.append(
            {"text": "Rules checked stock and store policy", "state": "done", "parallel": False}
        )
    # Conditions the finished run could not verify. Checking them is a person's action.
    missing = (
        [REQUIREMENT_LABELS.get(name, name) for name, value in facts.items() if value is None]
        if act["state"] == "finished"
        else []
    )
    case = c.execute(
        sa.select(db.cases.c.status, db.cases.c.proposal_id).where(db.cases.c.id == case_id)
    ).one()
    changed = _changed_since_approval(c, case_id) if act["state"] == "finished" else []
    return {
        "type": "investigation",
        "case_id": case_id,
        "order": act["order"],
        "state": act["state"],
        "met": sum(value is True for value in facts.values()),
        "conditions": len(facts),
        "steps": lines,
        "unverified": missing,
        "changed_since_approval": changed,
        # Re-checking helps when a model under-read, or when records changed after an
        # approval. When the deterministic checks already left a gap, a person decides.
        "can_check_missing": case.status in INVESTIGABLE
        and (
            bool(changed)
            or (
                bool(missing)
                and run["mode"] != "rules"
                and not any(value is False for value in facts.values())
                and case.proposal_id is None
            )
        ),
    }


def _changed_since_approval(c, case_id):
    """Conditions whose records changed after approval, if no run has re-checked them since."""
    events = db.case_events.c
    started = c.scalar(
        sa.select(sa.func.max(events.sequence)).where(
            events.case_id == case_id, events.kind == "adaptive_started"
        )
    )
    details = c.execute(
        sa.select(events.details)
        .where(
            events.case_id == case_id,
            events.kind == "approval_invalidated",
            events.sequence > (started or 0),
        )
        .order_by(events.sequence.desc())
        .limit(1)
    ).scalar()
    changed = ((details or {}).get("check") or {}).get("changed_requirements") or []
    return [REQUIREMENT_LABELS.get(name, name) for name in changed]


def check_missing(c, engine, store, case_id, request_id, actor):
    """A person asked to check what the last run left unverified.

    A proposal binds to one run's evidence, so this starts a fresh deterministic run:
    the server's fixed read order, read-only tools, no model. It re-confirms the
    verified conditions and reads the missing ones, then joins as usual.
    """
    from decisionops.agents.investigation_worker import enqueue

    case = authorized_case(c, case_id, store)
    request = "COPILOT-CHECK-" + request_id
    earlier = c.execute(
        sa.select(db.case_events.c.details["run_id"].astext).where(
            db.case_events.c.case_id == case_id,
            db.case_events.c.kind == "staff_investigation_requested",
            db.case_events.c.details["request_id"].astext == request,
        )
    ).scalar()
    if earlier:  # A retried click returns the run it already started.
        return {"run_id": earlier, "state": "requested"}
    card = investigation_card(c, case_id)
    if card is None or card["state"] == "not_started":
        raise ValueError("This case has not been investigated yet")
    if card["state"] == "finished" and not card["can_check_missing"]:
        raise ValueError("Nothing is left to check for this case")
    run = enqueue(
        c,
        engine,
        case_id,
        "Staff asked to check the conditions the last investigation left unverified.",
        request,
        case["generation"],
        "rules",
        actor=actor,
    )
    return {"run_id": run["id"], "state": run["state"]}


def evidence_card(c, store, case_id):
    from decisionops.agents.investigation_worker import view
    from decisionops.platforms import client as platforms

    case = c.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one()
    number = c.scalar(
        sa.select(db.orders.c.display_number).where(db.orders.c.id == case["order_id"])
    )
    # Shop and carrier records come through the platform ports (in-process or MCP).
    order = platforms.shop(c, store).get_order(number)
    wanted = list(case["request"]["items"])
    lines = [line for line in order["lines"] if line["variant_id"] in wanted]
    stock = platforms.shop(c, store).get_stock(wanted)
    events = [
        row
        for row in platforms.carrier(c, store).tracking_events(case["request"]["shipment_id"])
        if row["verified"]
    ]
    city = c.scalar(
        sa.select(db.delivery_parcels.c.city).where(
            db.delivery_parcels.c.shipment_id == case["request"]["shipment_id"]
        )
    )
    run = view(c, case_id, include_policy_citation=True)
    current = bool(run and not run.get("historical") and run["evidence_current"])
    facts = run["facts"] if current else {}
    # A record is shown as known only once the condition it supports has been read.
    stock_checked = facts.get("stock_available") is not None
    carrier_checked = facts.get("loss_confirmed") is not None
    citation = (run or {}).get("policy_check")
    return {
        "type": "evidence",
        "case_id": case_id,
        "order": _short(order["number"]),
        "customer": order["customer"],
        "city": city,
        "currency": order["currency"],
        "items": [
            {
                "variant": row["variant_id"],
                "quantity": case["request"]["items"][row["variant_id"]],
                "unit_price_minor": row["unit_price_minor"],
                # After creation the live count already includes this replacement: do not show it as evidence.
                "available": stock.get(row["variant_id"])
                if stock_checked and not (run or {}).get("settled")
                else None,
            }
            for row in lines
        ],
        "stock_checked": stock_checked,
        "carrier": (events and carrier_checked)
        and {
            "status": events[-1]["status"].replace("_", " "),
            "at": events[-1]["event_at"],
            "verified": True,
        },
        "carrier_checked": carrier_checked,
        "evidence_current": current,
        # True once the replacement exists: these are the conditions as checked before it was created.
        "recorded_at_creation": bool(run and run.get("settled")),
        "facts": [
            {"name": REQUIREMENT_LABELS.get(name, name.replace("_", " ")), "value": value}
            for name, value in facts.items()
        ],
        "citation": citation["citation"] if citation else None,
    }


def proposal_card(c, case_id, role):
    from decisionops.domain.cases import show_case

    case = show_case(c, case_id)
    proposal = case.get("proposal")
    if not proposal:
        return None
    document = proposal["document"]
    resolution = document.get("resolution", {}) or {}
    action = resolution.get("action", "replace")
    approval = case.get("approval")
    operation = (
        c.execute(
            sa.select(db.operations.c.id, db.operations.c.completed_at).where(
                db.operations.c.case_id == case_id
            )
        )
        .mappings()
        .one_or_none()
    )
    pending = None
    if case.get("approval_id"):
        pending = (
            c.execute(
                sa.select(db.policy_confirmations.c.due_at, db.policy_confirmations.c.status).where(
                    db.policy_confirmations.c.review_id == case["approval_id"]
                )
            )
            .mappings()
            .one_or_none()
        )
    return {
        "type": "proposal",
        "case_id": case_id,
        "order": _short(_order(c, case_id)),
        "action": action,
        "items": document.get("items") or case["request"]["items"],
        "status": case["status"],
        "generation": case["generation"],
        "proposal_id": proposal["id"],
        "content_hash": proposal["content_hash"],
        "approved_by": approval
        and ("approval policy" if approval["actor"].startswith("policy:") else "you"),
        "approved_at": approval
        and approval.get("created_at")
        and approval["created_at"].isoformat(),
        "operation_id": approval and approval.get("operation_id"),
        "created": bool(operation) or case["status"] == "executed",
        "undo_due_at": pending
        and pending["status"] == "pending"
        and pending["due_at"].isoformat()
        or None,
        "can_approve": role == "approver",
        "notice": _check_notice(c, case["order_id"]),
        "policy_note": _policy_note(c, case_id),
    }


def _check_notice(c, order_id):
    from decisionops.platforms.snapshot import unavailable_checks, unavailable_notice

    return unavailable_notice(unavailable_checks(c, order_id))


_KIND_WORDS = {
    "damage": "damage",
    "wrong_item": "wrong item",
    "label": "parcel label",
    "proof_of_delivery": "proof of delivery",
    "signature": "signature",
}


def _photo_label(source, kind):
    if source == "customer_photo":
        return "Customer photo (" + _KIND_WORDS.get(kind, kind) + ")"
    if source == "carrier":
        return "Carrier photo (" + _KIND_WORDS.get(kind, kind) + ")"
    return "Proof of delivery photo" if kind == "slip" else "Damage photo"


# Findings stored before models were limited to transcription. They were a model's verdict, so
# they are never shown or used.
LEGACY_VERDICTS = {"address_match", "item_match"}


def _address_checks(c, case_id, source, read):
    """Compare an address a photo shows with the parcel's delivery address, in code."""
    from decisionops.domain.address_check import compare

    seen = next((f for f in read if f.get("field") == "address_text"), None)
    if not seen or seen.get("needs_staff_review"):
        return []
    parcel = (
        c.execute(
            sa.select(db.delivery_parcels.c.delivery_address, db.delivery_parcels.c.city)
            .join(db.cases, db.cases.c.order_id == db.delivery_parcels.c.order_id)
            .where(db.cases.c.id == case_id)
            .limit(1)
        )
        .mappings()
        .first()
    )
    if not parcel or not parcel["delivery_address"]:
        return []
    verdict = compare(parcel["delivery_address"], parcel["city"], seen.get("value"))
    if verdict == "unknown":
        return []
    return [
        {
            "source": source,
            "field": "address_check",
            "value": "same as the order address"
            if verdict == "match"
            else f"different from the order address ({parcel['delivery_address']})",
            "confidence": None,
            "needs_staff_review": verdict == "mismatch",
            "label": "code-verified",
        }
    ]


def _findings(c, case_id):
    findings = []
    for details in c.execute(
        sa.select(db.case_events.c.details)
        .where(db.case_events.c.case_id == case_id, db.case_events.c.kind == "carrier_note_read")
        .order_by(db.case_events.c.created_at)
    ).scalars():
        findings += [{**f, "source": "Carrier note"} for f in details.get("findings", [])]
    for kind, result, source in c.execute(
        sa.select(
            db.visual_evidence.c.kind, db.visual_evidence.c.result, db.visual_evidence.c.source
        )
        .where(db.visual_evidence.c.case_id == case_id)
        .order_by(db.visual_evidence.c.created_at)
    ).tuples():
        label = _photo_label(source, kind)
        read = [
            f for f in (result or {}).get("findings", []) if f.get("field") not in LEGACY_VERDICTS
        ]
        fell_back = (result or {}).get("fell_back_from")
        findings += [
            {**f, "source": label, **({"fell_back_from": fell_back} if fell_back else {})}
            for f in read
        ]
        findings += _address_checks(c, case_id, label, read)
        if not read:
            findings.append(
                {
                    "source": label,
                    "field": "photo",
                    "value": "nothing could be read, please look at it",
                    "confidence": None,
                    "needs_staff_review": True,
                }
            )
    for details in c.execute(
        sa.select(db.case_events.c.details)
        .where(
            db.case_events.c.case_id == case_id, db.case_events.c.kind == "carrier_proof_received"
        )
        .order_by(db.case_events.c.created_at)
    ).scalars():
        place = details.get("location")
        if place:
            findings.append(
                {
                    "source": "Carrier proof of delivery",
                    "field": "location",
                    "value": place.get("label") or "recorded",
                    "confidence": None,
                    "needs_staff_review": False,
                    "label": "carrier record",
                }
            )
    retrying = set(
        c.execute(
            sa.select(db.case_events.c.details["image_id"].astext).where(
                db.case_events.c.case_id == case_id,
                db.case_events.c.kind == "photo_read_retrying",
            )
        ).scalars()
    )
    unread = c.execute(
        sa.select(db.evidence_images.c.id, db.evidence_images.c.source, db.evidence_images.c.kind)
        .outerjoin(db.visual_evidence, db.visual_evidence.c.image_id == db.evidence_images.c.id)
        .where(db.evidence_images.c.case_id == case_id, db.visual_evidence.c.id.is_(None))
        .order_by(db.evidence_images.c.created_at)
    ).tuples()
    for image_id, source, kind in unread:
        waiting = image_id in retrying
        findings.append(
            {
                "source": _photo_label(source, kind),
                "field": "photo",
                "value": "Reading the photo, retrying (model busy)"
                if waiting
                else "not read yet, please look at it",
                "confidence": None,
                "needs_staff_review": True,
                "label": "retrying" if waiting else "unread",
            }
        )
    return [
        {
            "source": f["source"],
            "field": FIELD_LABELS.get(f.get("field"), str(f.get("field"))),
            "value": f.get("value"),
            "confidence": f.get("confidence"),
            "needs_staff_review": bool(f.get("needs_staff_review")),
            "quote": f.get("quote") if isinstance(f.get("quote"), str) else None,
            "label": f.get("label") or ("unread" if f.get("field") == "photo" else "model-read"),
            **(
                {"model_id": f.get("model_id"), "fell_back_from": f["fell_back_from"]}
                if f.get("fell_back_from")
                else {}
            ),
        }
        for f in findings
    ]


def conflict_card(c, case_id, now=None):
    from decisionops.store.conflict_evidence import build_workup

    case = c.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one()
    workup = build_workup(c, case, clock(c, now))
    if not workup:
        return None
    names = {
        "carrier": "Carrier scan",
        "proof": "Proof of delivery",
        "pickup": "Pickup point record",
        "customer_reply": "Customer",
    }
    findings = _findings(c, case_id)
    verify = ["Which record is right about whether the parcel arrived"]
    if any(f["label"] == "code-verified" and f["needs_staff_review"] for f in findings):
        verify.append("An address in a photo differs from the order address")
    if any(f["label"] == "model-read" and f["needs_staff_review"] for f in findings):
        verify.append("Model-read findings below the confidence threshold")
    if workup.get("draft_question"):
        verify.append("Ask the customer about a locker, pickup point or neighbour")
    return {
        "type": "conflict",
        "case_id": case_id,
        "order": _short(_order(c, case_id)),
        "sources": [
            {
                "source": names.get(row["source"], row["source"]),
                "says": row["status"].replace("_", " "),
            }
            for row in workup["source_summary"]
        ],
        "unresolved": workup["unresolved"],
        "suggestion": workup["suggestion"],
        "findings": findings,
        "verify": verify,
        "draft_question": workup.get("draft_question"),
    }


def case_cards(c, store, case_id, role, *, now=None):
    cards = [card for card in (investigation_card(c, case_id),) if card]
    if not cards or cards[0]["state"] == "finished":
        cards.append(evidence_card(c, store, case_id))
        conflict = conflict_card(c, case_id, now)
        if conflict:
            cards.append(conflict)
        proposal = proposal_card(c, case_id, role)
        if proposal:
            cards.append(proposal)
    return cards


# --- batch ---------------------------------------------------------------------


def _simple_lost(row):
    return (
        row["carrier_status"] == "lost"
        and "carrier_conflict" not in row["triggers"]
        and "customer_claim" not in row["triggers"]
    )


def batch_card(c, store, *, batch_id=None, candidates=None, now=None):
    """A guided batch: every case sits in exactly one group, and each group offers an action.

    Groups come from each case's current state, so a case re-checked after the batch
    moves on as soon as its new proposal exists.
    """
    from decisionops.agents import batches
    from decisionops.store.approval_settings import current, shadow_report

    policy = current(c, store)
    stats = shadow_report(c, store)["statistics"]
    rows = batches.view(c, store, batch_id)["rows"] if batch_id else []
    as_of = clock(c, now)
    groups = {
        name: []
        for name in ("ready", "approved", "created", "incomplete", "needs_you", "in_progress")
    }
    for row in rows:
        group, entry = _batch_row(c, policy, row, as_of)
        groups[group].append(entry)
    settling = (
        groups["in_progress"]
        or any(r["creating"] or r["undo_due_at"] for r in groups["approved"])
        or (policy["mode"] == "on" and any(r["forecast"] for r in groups["ready"]))
    )
    return {
        "type": "batch",
        "batch_id": batch_id,
        "policy": {
            "mode": policy["mode"],
            "version": policy["version"],
            "limit_minor": policy["rules"]["limit_minor"],
        },
        "agreement": {
            **{k: stats[k] for k in ("reviewed", "agreed", "unsafe")},
            "text": agreement_sentence(stats),  # the same plain words the Copilot says
        },
        "candidates": candidates or [],
        **groups,
        "finished": bool(batch_id) and not settling,
    }


def _policy_note(c, case_id, role_policy=None):
    """Why the approval policy leaves this proposal to a person, in one sentence, else None.

    Silent while the policy is off or when it would approve: only a manual decision needs saying.
    """
    from decisionops.domain.investigations import load_proposal
    from decisionops.platforms.snapshot import unavailable_notice
    from decisionops.store.approval_automation import policy_disposition
    from decisionops.store.approval_settings import current

    case = c.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one()
    if case["status"] != "awaiting_review" or not case["proposal_id"]:
        return None
    store_id = c.scalar(sa.select(db.orders.c.store_id).where(db.orders.c.id == case["order_id"]))
    policy = role_policy or current(c, store_id)
    if policy["mode"] == "off":
        return None
    decision = policy_disposition(c, case, policy, load_proposal(c, case["proposal_id"]), clock(c))
    if decision["decision"] != "manual":
        return None
    return plain_reason(decision["reason"], unavailable_notice(decision.get("unavailable") or []))


def _batch_row(c, policy, row, as_of):
    from decisionops.domain.investigations import load_proposal
    from decisionops.platforms.snapshot import unavailable_notice
    from decisionops.store.approval_automation import policy_disposition

    case_id = row["case_id"]
    case = c.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one()
    entry = {"case_id": case_id, "order": _short(row["number"]), "note": row["note"]}
    running = c.scalar(
        sa.select(sa.func.count())
        .select_from(db.adaptive_runs)
        .where(db.adaptive_runs.c.case_id == case_id, db.adaptive_runs.c.state == "active")
    )
    if running or row["state"] in ("queued", "running"):
        return "in_progress", {**entry, "note": "Checking recorded delivery evidence."}
    actor = case["approval_id"] and c.scalar(
        sa.select(db.reviews.c.actor).where(db.reviews.c.id == case["approval_id"])
    )
    by = "policy" if actor and actor.startswith("policy:") else "you"
    if case["status"] == "executed" or row["state"] == "created":
        return "created", {**entry, "by": by if actor else "you", "note": "Replacement recorded"}
    if case["status"] == "approved":
        pending = c.execute(
            sa.select(db.policy_confirmations.c.due_at).where(
                db.policy_confirmations.c.review_id == case["approval_id"],
                db.policy_confirmations.c.status == "pending",
            )
        ).scalar()
        creating = c.scalar(
            sa.select(sa.func.count())
            .select_from(db.jobs)
            .where(db.jobs.c.case_id == case_id, db.jobs.c.status.in_(("queued", "running")))
        )
        return "approved", {
            **entry,
            "by": by,
            "operation_id": c.scalar(
                sa.select(db.reviews.c.operation_id).where(db.reviews.c.id == case["approval_id"])
            ),
            "undo_due_at": pending.isoformat() if pending else None,
            "creating": bool(creating),
            "note": "Approved by the policy" if by == "policy" else "Approved by you",
        }
    if case["status"] == "awaiting_review" and case["proposal_id"]:
        proposal = load_proposal(c, case["proposal_id"])
        decision = policy_disposition(c, case, policy, proposal, as_of)
        return "ready", {
            **entry,
            "action": (proposal["document"].get("resolution") or {}).get("action", "replace"),
            "generation": case["generation"],
            "proposal_id": proposal["id"],
            "content_hash": proposal["content_hash"],
            "forecast": decision["decision"] in ("would_approve", "approve"),
            "note": plain_reason(
                decision["reason"], unavailable_notice(decision.get("unavailable") or [])
            ),
            "notice": unavailable_notice(decision.get("unavailable") or []),
        }
    investigation = investigation_card(c, case_id)
    if investigation and investigation["can_check_missing"]:
        return "incomplete", {
            **entry,
            "unverified": investigation["unverified"],
            "changed": investigation["changed_since_approval"],
        }
    if investigation and investigation["unverified"]:
        entry["note"] = (
            "Not checked yet: "
            + ", ".join(_plain_unknown(name) for name in investigation["unverified"])
            + ". Open the case to decide."
        )
    return "needs_you", entry


# --- drafts --------------------------------------------------------------------


def _plain_unknown(label):
    """A condition the run could not verify, in words a person can act on."""
    text = label[:1].lower() + label[1:]
    return {
        "no previous compensation": "compensation history",
        "in stock": "stock",
        "not a repeat claimer": "the customer's earlier claims",
    }.get(text, text)


def draft_hash(case_id, text, conflict_question):
    """What a customer reply draft says and which case it is for. A changed draft has a different hash."""
    import hashlib
    import json

    payload = json.dumps([case_id, text, bool(conflict_question)], ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def reply_drafts(c, store, case_ids):
    from decisionops.agents import batches
    from decisionops.agents.investigation_worker import view

    cards = []
    for case_id in case_ids:
        case = c.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one()
        attached = c.scalar(
            sa.select(sa.func.count())
            .select_from(db.customer_reports)
            .where(
                db.customer_reports.c.store_id == store,
                db.customer_reports.c.case_id == case_id,
                db.customer_reports.c.conversation_id.is_not(None),
            )
        )
        conflict = conflict_card(c, case_id)
        text, question = None, False
        if conflict and conflict["draft_question"]:
            from decisionops.chat.conflict_questions import latest

            # Link the customer's answer only when an investigation recorded the work-up.
            reviewed = latest(c, case_id, "carrier_conflict_reviewed")
            text, question = (
                conflict["draft_question"],
                bool(reviewed and reviewed.get("draft_question")),
            )
        else:
            run = view(c, case_id)
            entry = {"case_id": case_id, **({"run_id": run["id"]} if run else {"pending": True})}
            text = batches._row(
                c, store, entry, {**case, "display_number": _order(c, case_id)}, clock(c)
            )["draft"]
        if not text or not attached:
            # Customers without a conversation already received the sweep's fixed notice.
            continue
        cards.append(
            {
                "type": "draft",
                "kind": "customer_reply",
                "case_id": case_id,
                "order": _short(_order(c, case_id)),
                "customer": (_customer(c, store, case["order_id"]) or "").split(" ")[0] or None,
                "text": text,
                "conflict_question": question,
                "content_hash": draft_hash(case_id, text, question),
                "can_send": bool(attached),
                "source": "fixed template",
            }
        )
    return cards


def claim_drafts(c, store, case_ids):
    from decisionops.store.carrier_claims import claim_view

    cards = []
    for case_id in case_ids:
        # A claim follows a resolution: draft it only once the replacement exists.
        status = c.scalar(sa.select(db.cases.c.status).where(db.cases.c.id == case_id))
        if status != "executed":
            continue
        view = claim_view(c, store, case_id)
        if not view["draft"]:
            continue
        draft = view["draft"]
        cards.append(
            {
                "type": "draft",
                "kind": "carrier_claim",
                "case_id": case_id,
                "order": _short(draft["order_number"]),
                "text": draft["summary"],
                "amount_minor": draft["amount_minor"],
                "currency": draft["currency"],
                "content_hash": draft["content_hash"],
                "filed": view["receipt"] is not None,
                "receipt_status": (view["receipt"] or {}).get("status"),
            }
        )
    return cards


# --- the turn --------------------------------------------------------------------

INVESTIGABLE = ("open", "needs_review", "blocked", "escalated", "rejected")

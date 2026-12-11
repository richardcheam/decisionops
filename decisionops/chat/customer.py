"""Owned customer conversations; business authority stays with Commerce services."""

import re
import sqlalchemy as sa
from decisionops.store import schema as db
from decisionops.domain.cases import clock, identifier, event
from decisionops.chat.actions import (
    CustomerAction,
    DemoCustomerRouter,
    clear_report_intent,
    resolve_order_references,
    is_help_request,
)


CUSTOMER_HELP = (
    "I’m the shop’s support assistant. I can help you track a parcel, report it missing, "
    "or check a delivery case. What would you like to do?"
)
CUSTOMER_CLARIFY = "What are you trying to do? For example, you can ask “Where is my parcel?” or “How is my delivery case going?”"


def _social_reply(message):
    text = " ".join(message.casefold().split()).strip(" .!?")
    if re.fullmatch(r"hi(?: there)?|hello(?: there)?|hey|good (?:morning|afternoon|evening)", text):
        return "Hi! I’m your shop support assistant. How can I help today?"
    if text in ("who are you", "qui êtes-vous"):
        return "I’m the shop’s support assistant. What would you like to check?"
    if text in ("thanks", "thank you", "thanks a lot"):
        return "You’re welcome! Let me know if you need anything else."
    return None


SHOP_GUIDANCE = {
    "help": CUSTOMER_HELP,
    "returns_help": (
        "Contact the shop with your order reference and the item you want to return or exchange. "
        "Staff can check whether it qualifies and give you return instructions before you send it back."
    ),
    "refund_help": (
        "Contact the shop with your order reference and the reason for the request. "
        "Staff can check eligibility or look up your refund status. A refund request here does not issue a refund."
    ),
    "order_change_help": (
        "For an address change or cancellation, contact the shop as soon as possible with your order reference. "
        "Staff can check whether it is still possible, especially if the order has already shipped."
    ),
    "support_help": (
        "Contact the shop and include your order reference and a short description of what you need. "
        "If you already reported a missing parcel, include the case reference too."
    ),
}


def owned_order(c, customer, store, order):
    found = c.execute(
        sa.select(db.customer_orders.c.order_id).where(
            db.customer_orders.c.customer_id == customer,
            db.customer_orders.c.store_id == store,
            db.customer_orders.c.order_id == order,
        )
    ).scalar_one_or_none()
    if found is None:
        raise LookupError("Order not found")
    return found


def parcel(c, customer, store, shipment):
    row = (
        c.execute(
            sa.select(
                db.delivery_parcels.c.shipment_id,
                db.delivery_parcels.c.order_id,
                db.delivery_parcels.c.promised_at,
                db.shipments.c.carrier_status,
            )
            .join(
                db.customer_orders,
                sa.and_(
                    db.customer_orders.c.order_id == db.delivery_parcels.c.order_id,
                    db.customer_orders.c.store_id == db.delivery_parcels.c.store_id,
                ),
            )
            .join(db.shipments, db.shipments.c.id == db.delivery_parcels.c.shipment_id)
            .where(
                db.customer_orders.c.customer_id == customer,
                db.customer_orders.c.store_id == store,
                db.delivery_parcels.c.shipment_id == shipment,
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise LookupError("Parcel not found")
    return {
        "shipment_id": row["shipment_id"],
        "order_id": row["order_id"],
        "promised_at": row["promised_at"],
        "status": row["carrier_status"],
    }


def order(c, customer, store, identity):
    owned_order(c, customer, store, identity)
    display_number = c.execute(
        sa.select(db.orders.c.display_number).where(
            db.orders.c.id == identity, db.orders.c.store_id == store
        )
    ).scalar_one()
    shipments = c.execute(
        sa.select(db.delivery_parcels.c.shipment_id)
        .where(db.delivery_parcels.c.order_id == identity, db.delivery_parcels.c.store_id == store)
        .order_by(db.delivery_parcels.c.shipment_id)
    ).scalars()
    lines = c.execute(
        sa.select(
            db.order_lines.c.variant_id,
            db.order_lines.c.quantity,
            db.order_lines.c.unit_price_minor,
        )
        .where(db.order_lines.c.order_id == identity)
        .order_by(db.order_lines.c.variant_id)
    ).mappings()
    return {
        "id": identity,
        "display_number": display_number,
        "parcels": [parcel(c, customer, store, s) for s in shipments],
        "lines": [dict(line) for line in lines],
    }


def _order_summary(c, order_id, parcel_count):
    lines = c.execute(
        sa.select(db.order_lines.c.variant_id, db.order_lines.c.quantity)
        .where(db.order_lines.c.order_id == order_id)
        .order_by(db.order_lines.c.variant_id)
    )
    items = ", ".join(f"{quantity} × {variant.replace('-', ' ')}" for variant, quantity in lines)
    parcel_label = "parcel" if parcel_count == 1 else "parcels"
    display_number = c.scalar(
        sa.select(db.orders.c.display_number).where(db.orders.c.id == order_id)
    )
    subject = f"Order {display_number}" if display_number else "Your order"
    text = (
        f"{subject} includes {items or 'no recorded items'}. It has {parcel_count} {parcel_label}."
    )
    return {"intent": "order_summary", "text": text}


def orders(c, customer, store):
    identities = c.execute(
        sa.select(db.customer_orders.c.order_id)
        .where(db.customer_orders.c.customer_id == customer, db.customer_orders.c.store_id == store)
        .order_by(db.customer_orders.c.order_id)
    ).scalars()
    return [order(c, customer, store, i) for i in identities]


def case(c, customer, store, identity):
    row = (
        c.execute(
            sa.select(db.cases)
            .join(db.customer_orders, db.customer_orders.c.order_id == db.cases.c.order_id)
            .where(
                db.cases.c.id == identity,
                db.customer_orders.c.customer_id == customer,
                db.customer_orders.c.store_id == store,
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise LookupError("Case not found")
    # Never return staff assessment, notes, compensation, approval or stock records.
    resolution = None
    created = False
    operation = c.execute(
        sa.select(db.operations.c.id).where(db.operations.c.case_id == identity)
    ).scalar_one_or_none()
    if operation:
        from decisionops.domain.execution import reconcile

        result = reconcile(c, operation)
        if result["status"] == "verified":
            resolution = result.get("resolution", {"action": "replace"})
            created = resolution["action"] == "replace"
    if created:
        text = "Your replacement was created. It has not been shipped yet."
        status = "replacement_created"
    elif resolution:
        status, text = {
            "refund": ("refund_recorded", "We recorded a refund for your order."),
            "voucher": (
                "voucher_issued",
                "We issued a voucher for your order. See your updates for the code.",
            ),
            "wait_and_recheck": (
                "recheck_scheduled",
                "We scheduled a follow-up check on your parcel.",
            ),
        }[resolution["action"]]
    elif operation:
        text = "We are checking the result. Please wait for a confirmed update."
        status = "in_review"
    elif row["status"] in ("needs_review", "blocked", "rejected", "escalated"):
        text = "Your report needs a staff review. No replacement has been confirmed."
        status = "in_review"
    elif row["generation"]:
        text = "Staff are checking your report. No replacement has been confirmed yet."
        status = "in_review"
    else:
        text = "We received your report. Staff will check what happened."
        status = "received"
    from decisionops.chat.conflict_questions import pending_question
    from decisionops.store.photo_requests import photo_requested

    question = pending_question(c, identity)
    return {
        "case_id": identity,
        "order_id": row["order_id"],
        "shipment_id": row["request"]["shipment_id"],
        "status": status,
        "text": text,
        "replacement_created": created,
        **({"conflict_question": question} if question else {}),
        **({"photo_requested": True} if photo_requested(c, store, identity) else {}),
        "shipped": False,
    }


def owned_conversation(c, identity, customer, store, lock=False):
    query = (
        sa.select(db.customer_conversations)
        .join(db.customers, db.customers.c.id == db.customer_conversations.c.customer_id)
        .where(
            db.customer_conversations.c.id == identity,
            db.customer_conversations.c.customer_id == customer,
            db.customers.c.store_id == store,
        )
    )
    if lock:
        query = query.with_for_update()
    row = c.execute(query).mappings().one_or_none()
    if row is None:
        raise LookupError("Conversation not found")
    return dict(row)


def view(c, identity, customer, store):
    from decisionops.chat.customer_updates import replies

    conversation = owned_conversation(c, identity, customer, store)
    if conversation["selected_order_id"]:
        owned_order(c, customer, store, conversation["selected_order_id"])
    messages = [
        (r["created_at"], r["request_id"], {"message": r["message"], "response": r["response"]})
        for r in c.execute(
            sa.select(db.customer_messages)
            .where(db.customer_messages.c.conversation_id == identity)
            .order_by(db.customer_messages.c.created_at, db.customer_messages.c.request_id)
        ).mappings()
    ]
    references = list(
        c.execute(
            sa.select(db.customer_reports.c.case_id)
            .where(db.customer_reports.c.conversation_id == identity)
            .distinct()
        ).scalars()
    )
    # Replies follow the owned case across browser sessions and chats.
    for row in replies(c, customer, store):
        references.append(row["case_id"])
        messages.append(
            (
                row["created_at"],
                row["id"],
                {
                    "message": "",
                    "support_message_id": row["id"],
                    "response": {
                        "intent": "staff_reply",
                        "text": row["text"],
                        "case_id": row["case_id"],
                    },
                },
            )
        )
    return {
        "id": identity,
        "selected_order_id": conversation["selected_order_id"],
        "selected_shipment_id": conversation["selected_shipment_id"],
        "messages": [row[2] for row in sorted(messages, key=lambda row: row[:2])],
        "cases": [case(c, customer, store, i) for i in dict.fromkeys(references)],
    }


def create(c, customer, store):
    if (
        c.execute(
            sa.select(db.customers.c.id).where(
                db.customers.c.id == customer, db.customers.c.store_id == store
            )
        ).scalar_one_or_none()
        is None
    ):
        raise LookupError("Customer not found")
    identity = identifier("CUSTOMER-CHAT")
    c.execute(
        db.customer_conversations.insert().values(
            id=identity, customer_id=customer, created_at=clock(c)
        )
    )
    return view(c, identity, customer, store)


def select(c, identity, customer, store, order_id, shipment_id):
    owned_conversation(c, identity, customer, store, True)
    owned_order(c, customer, store, order_id)
    if shipment_id and parcel(c, customer, store, shipment_id)["order_id"] != order_id:
        raise LookupError("Parcel not found")
    c.execute(
        db.customer_conversations.update()
        .where(db.customer_conversations.c.id == identity)
        .values(selected_order_id=order_id, selected_shipment_id=shipment_id)
    )
    return view(c, identity, customer, store)


def message(c, identity, customer, store, text, request_id, router=None):
    conversation = owned_conversation(c, identity, customer, store, True)
    previous = (
        c.execute(
            sa.select(db.customer_messages).where(
                db.customer_messages.c.conversation_id == identity,
                db.customer_messages.c.request_id == request_id,
            )
        )
        .mappings()
        .one_or_none()
    )
    if previous:
        if previous["message"] != text:
            raise ValueError("Message request identity reused")
        # A replay acknowledges the original report, never replays a verified outcome.
        if previous["response"].get("case_id"):
            case(c, customer, store, previous["response"]["case_id"])
        return previous["response"]
    explicit_parcels = tuple(dict.fromkeys(re.findall(r"\bPARCEL-[A-Za-z0-9_-]+", text, re.I)))
    references, unknown_display_number = resolve_order_references(
        c, store, re.sub(r"\bPARCEL-[A-Za-z0-9_-]+", "", text, flags=re.I)
    )
    if unknown_display_number:
        raise LookupError("Order not found")
    for ref in references:
        owned_order(c, customer, store, ref)
    for ref in explicit_parcels:
        parcel(c, customer, store, ref.upper())
    case_refs = tuple(dict.fromkeys(re.findall(r"\bCASE-[A-Za-z0-9_-]+", text, re.I)))
    case_rows = [case(c, customer, store, ref) for ref in case_refs]
    order_id = conversation["selected_order_id"]
    shipment_id = conversation["selected_shipment_id"]
    conflict = False
    if len(case_rows) == 1:
        target = case_rows[0]
        conflict = (
            bool(references)
            and references[0] != target["order_id"]
            or bool(explicit_parcels)
            and explicit_parcels[0].upper() != target["shipment_id"]
        )
        if not conflict:
            order_id = target["order_id"]
            shipment_id = target["shipment_id"]
    ambiguous = len(references) > 1 or len(explicit_parcels) > 1 or len(case_rows) > 1 or conflict
    model_only = getattr(router, "model_only", False)
    social_reply = _social_reply(text)
    if ambiguous:
        default_action = CustomerAction("clarify")
    elif social_reply:
        default_action = CustomerAction("help")
    elif model_only:
        default_action = router.choose(text)
    else:
        default_action = DemoCustomerRouter().choose(text)
    if ambiguous:
        c.execute(
            db.customer_conversations.update()
            .where(db.customer_conversations.c.id == identity)
            .values(selected_order_id=None, selected_shipment_id=None)
        )
        result = {
            "intent": "clarify",
            "text": "Which order and parcel do you mean? Please select one.",
        }
    elif social_reply:
        result = {"intent": "help", "text": social_reply}
    elif default_action.kind == "help" and not is_help_request(text):
        result = {"intent": "clarify", "text": CUSTOMER_CLARIFY}
    elif default_action.kind in SHOP_GUIDANCE:
        result = {"intent": default_action.kind, "text": SHOP_GUIDANCE[default_action.kind]}

    else:
        if references:
            if order_id != references[0]:
                shipment_id = None
            order_id = references[0]
        if explicit_parcels:
            found = parcel(c, customer, store, explicit_parcels[0].upper())
            if references and found["order_id"] != order_id:
                raise LookupError("Parcel not found")
            order_id = found["order_id"]
            shipment_id = found["shipment_id"]
        if not order_id:
            result = {
                "intent": "clarify",
                "text": CUSTOMER_CLARIFY
                if default_action.kind == "clarify"
                else "Choose an order and I’ll check it for you.",
            }
        else:
            owned_order(c, customer, store, order_id)
            choices = order(c, customer, store, order_id)["parcels"]
            if shipment_id is None and len(choices) == 1:
                shipment_id = choices[0]["shipment_id"]
            if default_action.kind == "order_summary":
                result = _order_summary(c, order_id, len(choices))
            elif shipment_id is None:
                c.execute(
                    db.customer_conversations.update()
                    .where(db.customer_conversations.c.id == identity)
                    .values(selected_order_id=order_id, selected_shipment_id=None)
                )
                result = {
                    "intent": "clarify",
                    "text": "This order has more than one parcel. Which parcel do you mean?",
                    "parcels": [{"shipment_id": r["shipment_id"]} for r in choices],
                }
            else:
                found = parcel(c, customer, store, shipment_id)
                if found["order_id"] != order_id:
                    raise LookupError("Parcel not found")
                c.execute(
                    db.customer_conversations.update()
                    .where(db.customer_conversations.c.id == identity)
                    .values(selected_order_id=order_id, selected_shipment_id=shipment_id)
                )
                try:
                    action = router.choose(text) if router and not model_only else default_action
                    if not isinstance(action, CustomerAction):
                        raise ValueError("Invalid customer action")
                except (ValueError, TypeError, TimeoutError):
                    action = default_action
                if action.kind == "report_nonreceipt" and not clear_report_intent(text):
                    action = CustomerAction("clarify") if model_only else default_action
                if action.kind == "report_nonreceipt":
                    from decisionops.store.delivery import report_nonreceipt

                    report_nonreceipt(c, store, shipment_id)
                    case_id = c.execute(
                        sa.select(db.delivery_case_links.c.case_id).where(
                            db.delivery_case_links.c.store_id == store,
                            db.delivery_case_links.c.shipment_id == shipment_id,
                        )
                    ).scalar_one()
                    report_id = identifier("CUSTOMER-REPORT")
                    c.execute(
                        db.customer_reports.insert().values(
                            id=report_id,
                            conversation_id=identity,
                            customer_id=customer,
                            request_id=request_id,
                            case_id=case_id,
                            shipment_id=shipment_id,
                            store_id=store,
                            order_id=order_id,
                            message=text,
                            created_at=clock(c),
                        )
                    )
                    event(
                        c,
                        case_id,
                        "customer_report_received",
                        {"report_id": report_id, "message": text},
                        clock(c),
                    )
                    result = {
                        "intent": "report_nonreceipt",
                        "case_id": case_id,
                        "text": f"We received your report. Your case reference is {case_id}. Staff will check what happened.",
                    }
                elif action.kind == "case_status":
                    link = c.execute(
                        sa.select(db.delivery_case_links.c.case_id).where(
                            db.delivery_case_links.c.store_id == store,
                            db.delivery_case_links.c.shipment_id == shipment_id,
                        )
                    ).scalar_one_or_none()
                    result = {
                        "intent": "case_status",
                        "text": case(c, customer, store, link)["text"]
                        if link
                        else "There is no case for this parcel yet.",
                    }
                elif action.kind == "delivery_status":
                    result = {
                        "intent": "delivery_status",
                        "text": f"The carrier status for your parcel is {found['status'].replace('_', ' ')}.",
                        "shipment_id": shipment_id,
                        "status": found["status"],
                    }
                elif action.kind == "order_summary":
                    result = _order_summary(c, order_id, len(choices))
                elif action.kind in SHOP_GUIDANCE:
                    result = {"intent": action.kind, "text": SHOP_GUIDANCE[action.kind]}
                else:
                    result = {"intent": "clarify", "text": CUSTOMER_CLARIFY}
    if result["text"] == CUSTOMER_HELP:
        latest_text = c.scalar(
            sa.select(db.customer_messages.c.response["text"].astext)
            .where(db.customer_messages.c.conversation_id == identity)
            .order_by(db.customer_messages.c.created_at.desc())
            .limit(1)
        )
        if not is_help_request(text) or latest_text == CUSTOMER_HELP:
            result = {"intent": "clarify", "text": CUSTOMER_CLARIFY}
    c.execute(
        db.customer_messages.insert().values(
            conversation_id=identity,
            request_id=request_id,
            message=text,
            response=result,
            created_at=clock(c),
        )
    )
    return result

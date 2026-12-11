"""Persist clarification and require an explicit submission before linking a report."""

import re

import sqlalchemy as sa

from decisionops.chat import customer
from decisionops.chat.actions import resolve_order_references
from decisionops.chat.intake import Claim, next_intake_step, parse_claim
from decisionops.domain.cases import clock, event, identifier
from decisionops.store import schema as db
from decisionops.store.delivery import report_nonreceipt

QUESTION = "What’s the order number? If it has several parcels, include the parcel number shown in your orders."


def intake_node(action, payload):
    from decisionops.agents.graph import build_graph

    workflow = build_graph(entry="customer", intake=action)
    return workflow.invoke({"intake": payload})


def extract(extractor, text):
    return intake_node(
        lambda payload: {"outcome": {"finding": extractor(payload["text"])}},
        {"text": text},
    )["outcome"]["finding"]


def plan(claim, *, bound, asked, submitted):
    return intake_node(
        lambda payload: {"phase": next_intake_step(claim, **payload)},
        {"bound": bound, "asked": asked, "submitted": submitted},
    )["phase"]


def find(connection, conversation, owner, store, **key):
    table = db.customer_intakes
    return (
        connection.execute(
            sa.select(table).where(
                table.c.conversation_id == conversation,
                table.c.customer_id == owner,
                table.c.store_id == store,
                *(table.c[name] == value for name, value in key.items()),
            )
        )
        .mappings()
        .one_or_none()
    )


def owned_order_context(connection, owner, store, text, selection=None):
    references, unknown = resolve_order_references(connection, store, text)
    if unknown or len(references) > 1:
        return None
    order_id = references[0] if references else (selection or {}).get("selected_order_id")
    if not order_id:
        return None
    try:
        return customer.order(connection, owner, store, order_id)
    except LookupError:
        return None


def binding(connection, owner, store, text, *, selection=None):
    order = owned_order_context(connection, owner, store, text, selection)
    if not order:
        return None
    order_id = order["id"]
    parcels = [record["shipment_id"] for record in order["parcels"]]
    explicit_ids = {match.upper() for match in re.findall(r"\bPARCEL-[\w-]*", text, re.I)}
    raw_positions = re.findall(r"\b(?:parcel|colis)\s+#?(\d+(?:[.,]\d+)?)\b", text, re.I)
    if any(not match.isdecimal() for match in raw_positions):
        return None
    positions = {int(match) for match in raw_positions}
    if explicit_ids or positions:
        if len(explicit_ids) + len(positions) != 1:
            return None
        if explicit_ids:
            shipment_id = next(iter(explicit_ids))
            return [order_id, shipment_id] if shipment_id in parcels else None
        position = next(iter(positions))
        return [order_id, parcels[position - 1]] if 1 <= position <= len(parcels) else None
    selected = (selection or {}).get("selected_shipment_id")
    if selected in parcels:
        return [order_id, selected]
    return [order_id, parcels[0]] if len(parcels) == 1 else None


def public(row):
    state = row["state"]
    response = {"id": row["id"], "phase": state["phase"]}
    if state["phase"] == "clarify":
        response["question"] = (
            "Could you briefly describe what went wrong with this delivery?"
            if state["binding"]
            else QUESTION
        )
    if state["phase"] == "confirm" and state.get("scope"):
        response.update(state["scope"])
    if state.get("case_id"):
        response["case_id"] = state["case_id"]
    return response


def display_scope(order, target, finding):
    if not order or not target:
        return None
    parcels = [record["shipment_id"] for record in order["parcels"]]
    return {
        "order_number": order["display_number"],
        "parcel_number": parcels.index(target[1]) + 1,
        "claim_type": finding["claim_type"]["value"],
    }


def prepare(connection, conversation, owner, store, text, request_id, raw):
    selected = customer.owned_conversation(connection, conversation, owner, store, True)
    previous = find(connection, conversation, owner, store, request_id=request_id)
    if previous:
        if previous["message"] != text:
            raise ValueError("Request identity reused with different text")
        return {"id": previous["id"], **previous["state"]["initial"]}
    claim = parse_claim(raw, text) if raw is not None else None
    target = binding(connection, owner, store, text, selection=selected) if claim else None
    order = owned_order_context(connection, owner, store, text, selected) if claim else None
    finding = claim.model_dump() if claim else None
    state = {
        "order_context": order["id"] if order else None,
        "scope": display_scope(order, target, finding),
        "phase": plan(claim, bound=bool(target), asked=False, submitted=False),
        "finding": finding,
        "finding_source": "model-read" if claim else None,
        "binding": target,
    }
    intake_id = identifier("INTAKE")
    response = public({"id": intake_id, "state": state})
    state["initial"] = {key: value for key, value in response.items() if key != "id"}
    connection.execute(
        db.customer_intakes.insert().values(
            id=intake_id,
            conversation_id=conversation,
            customer_id=owner,
            store_id=store,
            request_id=request_id,
            message=text,
            state=state,
        )
    )
    return response


def advance(
    connection, conversation, owner, store, intake_id, request_id, *, answer=None, refinement=None
):
    customer.owned_conversation(connection, conversation, owner, store, True)
    row = find(connection, conversation, owner, store, id=intake_id)
    if row is None:
        raise LookupError("Intake not found")
    state = dict(row["state"])
    operation = "answer" if answer is not None else "submit"
    if previous := state.get(operation):
        if previous["request_id"] != request_id or previous.get("message") != answer:
            raise ValueError("This intake step has already been completed")
        return previous["response"]
    if operation == "answer":
        if state["phase"] != "clarify":
            raise ValueError("No clarification is pending")
        original = state["binding"]
        saved_order = state.get("order_context") or (original[0] if original else None)
        selection = {
            "selected_order_id": saved_order,
            "selected_shipment_id": original[1] if original else None,
        }
        order = owned_order_context(connection, owner, store, answer, selection)
        target = binding(connection, owner, store, answer, selection=selection)
        if target and (saved_order and target[0] != saved_order or original and target != original):
            target = None
        finding = Claim.model_validate(state["finding"])
        contradicts_nonreceipt = finding.claim_type.value == "not_received" and re.search(
            r"\b(?:(?:it|(?:my |the )?parcel|(?:my |the )?order) (?:has )?arrived|"
            r"(?:mon |le )?colis (?:est|a) arriv[ée]|i (?:found|received) (?:it|the parcel)|"
            r"j[’']ai (?:trouv[ée]|reçu) (?:le colis|mon colis))\b",
            answer,
            re.I,
        )
        changed_type = (
            refinement is not None and refinement.claim_type.value != finding.claim_type.value
        )
        if refinement is not None:
            state["refined_finding"] = refinement.model_dump()
            if (
                not changed_type
                and refinement.claim_type.confidence >= finding.claim_type.confidence
            ):
                finding = refinement
                state["finding"] = refinement.model_dump()
        state.update(
            binding=target,
            scope=display_scope(order, target, state["finding"]),
            phase=(
                "staff_read_bound"
                if target and (contradicts_nonreceipt or changed_type)
                else plan(finding, bound=bool(target), asked=True, submitted=False)
            ),
        )
    else:
        if state["phase"] != "confirm":
            raise ValueError("Confirm a report with a verified parcel first")
        order_id, parcel_id = state["binding"]
        parcel = customer.parcel(connection, owner, store, parcel_id)
        if parcel["order_id"] != order_id:
            raise LookupError("Parcel not found")
        claim = Claim.model_validate(state["finding"])
        if claim.claim_type.value != "not_received":
            state["phase"] = "staff_read_bound"
        else:
            report_nonreceipt(connection, store, parcel_id)
            case_id = connection.scalar(
                sa.select(db.delivery_case_links.c.case_id).where(
                    db.delivery_case_links.c.store_id == store,
                    db.delivery_case_links.c.shipment_id == parcel_id,
                )
            )
            report_id = identifier("CUSTOMER-REPORT")
            now = clock(connection)
            connection.execute(
                db.customer_reports.insert().values(
                    id=report_id,
                    conversation_id=conversation,
                    customer_id=owner,
                    request_id=intake_id,
                    case_id=case_id,
                    shipment_id=parcel_id,
                    store_id=store,
                    order_id=order_id,
                    message=row["message"],
                    created_at=now,
                )
            )
            event(
                connection,
                case_id,
                "customer_report_received",
                {"report_id": report_id, "message": row["message"]},
                now,
            )
            if (
                next_intake_step(claim, bound=True, asked=True, submitted=True)
                == "staff_read_bound"
            ):
                state["needs_staff_reading"] = True
                event(
                    connection,
                    case_id,
                    "customer_intake_needs_reading",
                    {"intake_id": intake_id},
                    now,
                )
            from decisionops.agents.image_reading import link_to_case

            link_to_case(connection, store, intake_id, case_id)
            state.update(phase="filed", case_id=case_id)
    response = public({"id": intake_id, "state": state})
    state[operation] = {"request_id": request_id, "message": answer, "response": response}
    connection.execute(
        db.customer_intakes.update()
        .where(db.customer_intakes.c.id == intake_id)
        .values(state=state)
    )
    return response

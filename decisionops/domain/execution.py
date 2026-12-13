"""Approved local replacement, atomic stock reservation, and ledger reconciliation."""

from datetime import timedelta

import sqlalchemy as sa

from decisionops.store import schema as db
from decisionops.domain.cases import clock, event, invalidate, lock_business, lock_case
from decisionops.domain.investigations import load_proposal, recheck
from decisionops.domain.read_tools import AssessmentRequest


def reconcile(connection, operation_id):
    operation = (
        connection.execute(sa.select(db.operations).where(db.operations.c.id == operation_id))
        .mappings()
        .one_or_none()
    )
    if operation is None:
        return {
            "status": "not_found",
            "operation_id": operation_id,
            "retry_requires_approval_check": True,
        }
    heads = (
        connection.execute(
            sa.select(db.replacement_orders).where(
                db.replacement_orders.c.operation_id == operation_id
            )
        )
        .mappings()
        .all()
    )
    lines = (
        connection.execute(
            sa.select(db.replacement_lines).where(
                db.replacement_lines.c.operation_id == operation_id
            )
        )
        .mappings()
        .all()
    )
    held = (
        connection.execute(
            sa.select(db.reservations).where(db.reservations.c.operation_id == operation_id)
        )
        .mappings()
        .all()
    )
    resolutions = (
        connection.execute(
            sa.select(db.resolutions).where(db.resolutions.c.operation_id == operation_id)
        )
        .mappings()
        .all()
    )
    expected = operation["request"]["items"]
    line_items = {row["variant_id"]: row["quantity"] for row in lines}
    held_items = {row["variant_id"]: row["quantity"] for row in held}
    covered = {
        row["variant_id"]: row["quantity"]
        for row in resolutions
        if row["kind"] == "replacement" and row["order_id"] == operation["order_id"]
    }
    refund_amount = connection.scalar(
        sa.select(db.refund_receipts.c.amount_minor).where(
            db.refund_receipts.c.operation_id == operation_id
        )
    )
    followup = (
        connection.execute(
            sa.select(db.resolution_followups).where(
                db.resolution_followups.c.operation_id == operation_id
            )
        )
        .mappings()
        .one_or_none()
    )
    if refund_amount is not None or followup is not None:
        review = (
            connection.execute(
                sa.select(db.reviews).where(db.reviews.c.id == operation["review_id"])
            )
            .mappings()
            .one()
        )
        proposal = load_proposal(connection, review["proposal_id"])
        case = (
            connection.execute(sa.select(db.cases).where(db.cases.c.id == operation["case_id"]))
            .mappings()
            .one()
        )
        refund_lines = {
            row["variant_id"]: row["quantity"]
            for row in resolutions
            if row["kind"] == "refund" and row["order_id"] == operation["order_id"]
        }
        resolution = proposal["document"].get("resolution", {})
        if followup is None:
            effect_matches = (
                resolution == {"action": "refund", "amount_minor": refund_amount}
                and refund_lines == expected
                and len(resolutions) == len(expected)
            )
            result_details = {"action": "refund", "amount_minor": refund_amount}
        else:
            action = followup["action"]
            result_details = {"action": action}
            if action == "voucher":
                result_details.update(
                    amount_minor=followup["amount_minor"], voucher_code=followup["voucher_code"]
                )
                effect_matches = resolution == {
                    "action": "voucher",
                    "amount_minor": followup["amount_minor"],
                } and followup["voucher_code"] == "MP-" + operation_id.removeprefix("OP-")
            else:
                result_details["due_at"] = followup["due_at"].isoformat()
                effect_matches = (
                    resolution.get("action") == "wait_and_recheck"
                    and type(resolution.get("recheck_after_hours")) is int
                    and followup["due_at"]
                    == operation["completed_at"]
                    + timedelta(hours=resolution["recheck_after_hours"])
                )
            effect_matches = effect_matches and refund_amount is None and not resolutions
        valid = (
            effect_matches
            and proposal["content_hash"] == review["content_hash"]
            and proposal["document"]["request"] == operation["request"] == case["request"]
            and not (heads or lines or held)
            and case["status"] == "executed"
            and case["approval_id"] == review["id"]
        )
        return {
            "status": "verified" if valid else "inconsistent",
            "operation_id": operation_id,
            "case_id": operation["case_id"],
            "order_id": operation["order_id"],
            "resolution": result_details,
        }
    inventory_issues = []
    for reservation in held:
        condition = sa.and_(
            db.inventory.c.store_id == reservation["store_id"],
            db.inventory.c.variant_id == reservation["variant_id"],
        )
        ledger_total = (
            sa.select(sa.func.coalesce(sa.func.sum(db.reservations.c.quantity), 0))
            .where(
                sa.and_(
                    db.reservations.c.store_id == reservation["store_id"],
                    db.reservations.c.variant_id == reservation["variant_id"],
                )
            )
            .scalar_subquery()
        )
        # One statement observes counter and ledger in one MVCC snapshot, including
        # idempotent execute retries whose transaction uses READ COMMITTED.
        stock = connection.execute(
            sa.select(db.inventory.c.reserved, ledger_total).where(condition)
        ).one_or_none()
        actual, total = stock if stock is not None else (None, None)
        if actual is None or actual < total:
            inventory_issues.append(
                {
                    "store_id": reservation["store_id"],
                    "variant_id": reservation["variant_id"],
                    "reserved_counter": actual,
                    "ledger_reserved": total,
                }
            )
    case = (
        connection.execute(sa.select(db.cases).where(db.cases.c.id == operation["case_id"]))
        .mappings()
        .one_or_none()
    )
    lifecycle_matches = (
        case is not None
        and case["status"] == "executed"
        and case["approval_id"] == operation["review_id"]
        and case["request"] == operation["request"]
    )
    valid = (
        len(heads) == 1
        and line_items == held_items == covered == expected
        and not inventory_issues
        and lifecycle_matches
    )
    return {
        "status": "verified" if valid else "inconsistent",
        "operation_id": operation_id,
        "case_id": operation["case_id"],
        "order_id": operation["order_id"],
        "replacement_id": heads[0]["id"] if len(heads) == 1 else None,
        "items": expected,
        "inventory_issues": inventory_issues,
        "reservations": [dict(row) for row in held],
        "resolutions": [dict(row) for row in resolutions],
        "completed_at": operation["completed_at"],
        "meaning": "Replacement recorded and stock reserved in fictional store; not shipped",
    }


def execute(connection, case_id, operation_id, now=None, *, policy_actor=None, check_source=True):
    case = lock_case(connection, case_id)
    existing = connection.execute(
        sa.select(db.operations.c.case_id).where(db.operations.c.id == operation_id)
    ).scalar_one_or_none()
    if existing is not None:
        if existing != case_id:
            raise ValueError("Operation belongs to another case")
        return reconcile(connection, operation_id)
    if case["status"] != "approved" or not case["approval_id"]:
        raise ValueError("Execution requires an active staff approval")
    approval = (
        connection.execute(
            sa.select(db.reviews).where(
                sa.and_(
                    db.reviews.c.id == case["approval_id"],
                    db.reviews.c.case_id == case_id,
                    db.reviews.c.generation == case["generation"],
                    db.reviews.c.proposal_id == case["proposal_id"],
                    db.reviews.c.decision == "approve",
                    db.reviews.c.operation_id == operation_id,
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if approval is None:
        raise ValueError("Operation does not match the active approved review")
    if approval["actor"].startswith("policy:"):
        pending = (
            connection.execute(
                sa.select(db.policy_confirmations).where(
                    db.policy_confirmations.c.review_id == approval["id"],
                    db.policy_confirmations.c.status == "pending",
                )
            )
            .mappings()
            .one_or_none()
        )
        if (
            policy_actor != approval["actor"]
            or pending is None
            or clock(connection, now) < pending["due_at"]
        ):
            raise ValueError("Policy approval must finish its undo window before confirmation")
    proposal = load_proposal(connection, case["proposal_id"])
    if (
        proposal["content_hash"] != approval["content_hash"]
        or proposal["document"]["request"] != case["request"]
    ):
        raise ValueError("Approval/proposal/request binding is inconsistent")
    resolution = proposal["document"].get("resolution", {"action": "replace"})
    if resolution["action"] not in {"replace", "refund", "voucher", "wait_and_recheck"}:
        raise ValueError("Selected resolution has no execution handler")
    request = AssessmentRequest(**case["request"])
    order = lock_business(connection, request)
    now = clock(connection, now)
    if check_source:
        # Re-read the order through the shop port: a change at the source makes the proposal
        # stale and returns it to staff. An unreachable platform raises, and nothing executes.
        from decisionops.platforms.snapshot import gate

        changed = gate(connection, case, now)
        if changed:
            return invalidate(connection, case, changed, now)
    check = recheck(connection, case["proposal_id"], now)
    if check["status"] != "valid_for_review":
        return invalidate(connection, case, check, now)
    connection.execute(
        db.operations.insert().values(
            id=operation_id,
            review_id=approval["id"],
            case_id=case_id,
            order_id=case["order_id"],
            request=case["request"],
            completed_at=now,
        )
    )
    action = resolution["action"]
    if action != "replace":
        if action == "refund":
            connection.execute(
                db.refund_receipts.insert().values(
                    operation_id=operation_id, amount_minor=resolution["amount_minor"]
                )
            )
            connection.execute(
                db.resolutions.insert(),
                [
                    {
                        "id": "RES-" + operation_id + "-" + variant,
                        "order_id": case["order_id"],
                        "variant_id": variant,
                        "quantity": quantity,
                        "kind": "refund",
                        "operation_id": operation_id,
                        "created_at": now,
                    }
                    for variant, quantity in sorted(request.items.items())
                ],
            )
        else:
            fields = (
                {
                    "amount_minor": resolution["amount_minor"],
                    "voucher_code": "MP-" + operation_id.removeprefix("OP-"),
                }
                if action == "voucher"
                else {"due_at": now + timedelta(hours=resolution["recheck_after_hours"])}
            )
            connection.execute(
                db.resolution_followups.insert().values(
                    operation_id=operation_id, action=action, **fields
                )
            )
        connection.execute(
            db.cases.update()
            .where(db.cases.c.id == case_id)
            .values(status="executed", updated_at=now)
        )
        result = reconcile(connection, operation_id)
        if result["status"] != "verified":
            raise ValueError("Resolution records inconsistent; roll back and investigate")
        event(
            connection,
            case_id,
            "executed",
            {"operation_id": operation_id, **result["resolution"]},
            now,
        )
        return result
    replacement_id = "REPL-" + operation_id
    # Ship to the address the shop holds now: the gate above has just brought it up to date.
    shipping = (
        connection.execute(
            sa.select(db.orders.c.shipping_address, db.orders.c.shipping_city).where(
                db.orders.c.id == case["order_id"]
            )
        )
        .mappings()
        .one()
    )
    connection.execute(
        db.replacement_orders.insert().values(
            id=replacement_id,
            operation_id=operation_id,
            created_at=now,
            ship_to_address=shipping["shipping_address"],
            ship_to_city=shipping["shipping_city"],
        )
    )
    for variant, quantity in sorted(request.items.items()):
        updated = connection.execute(
            db.inventory.update()
            .where(
                sa.and_(
                    db.inventory.c.store_id == order["store_id"],
                    db.inventory.c.variant_id == variant,
                    db.inventory.c.on_hand - db.inventory.c.reserved >= quantity,
                )
            )
            .values(reserved=db.inventory.c.reserved + quantity)
        )
        if updated.rowcount != 1:
            # Never return a normal result after partial writes: caller must roll back.
            raise ValueError("Stock update failed; roll back transaction and reinvestigate")
        resolution_id = "RES-" + operation_id + "-" + variant
        connection.execute(
            db.resolutions.insert().values(
                id=resolution_id,
                order_id=case["order_id"],
                variant_id=variant,
                quantity=quantity,
                kind="replacement",
                operation_id=operation_id,
                created_at=now,
            )
        )
        connection.execute(
            db.replacement_lines.insert().values(
                replacement_id=replacement_id,
                variant_id=variant,
                operation_id=operation_id,
                order_id=case["order_id"],
                quantity=quantity,
                resolution_id=resolution_id,
            )
        )
        connection.execute(
            db.reservations.insert().values(
                operation_id=operation_id,
                variant_id=variant,
                store_id=order["store_id"],
                quantity=quantity,
            )
        )
    connection.execute(
        db.cases.update().where(db.cases.c.id == case_id).values(status="executed", updated_at=now)
    )
    event(
        connection,
        case_id,
        "executed",
        {
            "operation_id": operation_id,
            "replacement_id": replacement_id,
            "ship_to": [shipping["shipping_address"], shipping["shipping_city"]],
        },
        now,
    )
    result = reconcile(connection, operation_id)
    if result["status"] != "verified":
        raise ValueError("Replacement records inconsistent; roll back and investigate")
    return result

"""Evaluate saved proposals and apply the manager's approval policy."""

from datetime import timedelta

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from decisionops.domain.approval_policy import evaluate
from decisionops.domain.cases import clock, event, lock_business, lock_case, review_case
from decisionops.domain.execution import execute
from decisionops.domain.investigations import load_proposal, recheck
from decisionops.domain.read_tools import AssessmentRequest
from decisionops.domain.resolution_evidence import resolution_eligibility
from decisionops.store import schema as db
from decisionops.store import approval_brakes
from decisionops.domain.brakes import reason_for
from decisionops.store.approval_settings import current


def _lock_policy(connection, store_id):
    connection.execute(
        sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtext("approval-policy:" + store_id)))
    )


def _cancel(connection, pending, actor, reason, now):
    approval_brakes.close(
        connection, pending["review_id"], "undone" if reason == "staff_undo" else "cancelled", now
    )
    connection.execute(
        db.policy_confirmations.update()
        .where(db.policy_confirmations.c.review_id == pending["review_id"])
        .values(status="cancelled")
    )
    connection.execute(
        db.cases.update()
        .where(db.cases.c.id == pending["case_id"], db.cases.c.approval_id == pending["review_id"])
        .values(status="needs_review", approval_id=None, updated_at=now)
    )
    event(
        connection,
        pending["case_id"],
        "policy_approval_cancelled",
        {
            "actor": actor,
            "version": pending["version"],
            "reason": reason,
            "review_id": pending["review_id"],
        },
        now,
    )


def cancel_approval(
    connection, store_id, case_id, actor, *, override_code=None, override_note=None, now=None
):
    from decisionops.domain.overrides import record, validate_override

    case = lock_case(connection, case_id)
    now = clock(connection, now)
    pending = (
        connection.execute(
            sa.select(db.policy_confirmations)
            .where(
                db.policy_confirmations.c.store_id == store_id,
                db.policy_confirmations.c.case_id == case_id,
                db.policy_confirmations.c.review_id == case["approval_id"],
                db.policy_confirmations.c.status == "pending",
            )
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )
    if pending is None or now >= pending["due_at"]:
        raise ValueError("No approval is within its undo window")
    override = validate_override(override_code, override_note)
    record(
        connection,
        case,
        load_proposal(connection, case["proposal_id"]),
        "undo_policy",
        actor,
        override,
        now,
    )
    _cancel(connection, pending, actor, "staff_undo", now)


def model_read_basis(assessment):
    """Required conditions that do not rest on a system of record or a code check.

    Each condition's read carries the id of its source. Only the database reads (`postgres-...`,
    which hold the shop's, the carrier's and our own records, or the result of code compared with
    them) count. A condition with no such read, or one whose source is anything else (a model's
    reading of a photo, a carrier note or a customer message), is returned, however confident it was.
    """
    from decisionops.domain.eligibility import REQUIREMENTS

    assessment = assessment or {}
    reads = {record.get("requirement"): record for record in assessment.get("read_tools", ())}
    facts = assessment.get("facts", {})
    basis = []
    for name in REQUIREMENTS:
        record = reads.get(name)
        if record is not None:
            if not str(record.get("source_id", "")).startswith("postgres-"):
                basis.append(name)
        elif facts.get(name) is True:  # a "met" condition that no recorded read supports
            basis.append(name)
    return basis


def policy_disposition(connection, case, policy, proposal, now):
    """Read-only: what this policy version decides for the exact proposal now."""
    case_id = case["id"]
    request = AssessmentRequest(**case["request"])
    check = recheck(connection, proposal["id"], now)
    fresh = check["current_assessment"]
    evidence = resolution_eligibility(connection, request, fresh, now, case_id=case_id)
    decision = {"decision": "manual", "reason": "proposal_or_evidence_changed"}
    from decisionops.platforms.snapshot import unavailable_checks

    unavailable = unavailable_checks(connection, case["order_id"])
    if check["status"] == "valid_for_review" and evidence:
        decision = evaluate(
            {**policy["rules"], "mode": policy["mode"]},
            claim_type=evidence["claim_type"],
            action=proposal["document"].get("resolution", {}).get("action", "replace"),
            facts=evidence["facts"],
            amount_minor=evidence["item_value_minor"],
            currency=evidence["currency"],
            conflict=evidence["facts"].get("evidence_conflict"),
            # True when any required condition rests only on something a model read.
            model_only=bool(model_read_basis(fresh)),
            unavailable=unavailable,
        )
    return decision


def _item_value(connection, case, now):
    request = AssessmentRequest(**case["request"])
    fresh = recheck(connection, case["proposal_id"], now)["current_assessment"]
    evidence = resolution_eligibility(connection, request, fresh, now, case_id=case["id"])
    return evidence["item_value_minor"]


def _brake(connection, case, store_id, policy, now):
    """Pause the policy (On to Shadow) if approving this case would exceed a cap.

    Runs under the per-store policy lock, so two workers cannot both slip under a cap.
    """
    amount = _item_value(connection, case, now)
    key = approval_brakes.customer_key(connection, case["order_id"])
    used = approval_brakes.usage(connection, store_id, key, now, case["id"])
    reason = reason_for(policy["rules"], used, amount)
    if reason:
        approval_brakes.pause(
            connection,
            store_id,
            policy,
            reason,
            {"case_id": case["id"], "amount_minor": amount, "usage": used},
            now,
        )
        event(
            connection,
            case["id"],
            "policy_paused",
            {"actor": approval_brakes.SYSTEM_PREFIX + reason, "reason": reason},
            now,
        )
    return reason


def _record_observation(connection, case, store_id, policy, proposal, now):
    case_id = case["id"]
    lock_business(connection, AssessmentRequest(**case["request"]))
    now = clock(connection, now)
    decision = policy_disposition(connection, case, policy, proposal, now)
    if decision["decision"] == "approve" and policy["mode"] == "on":
        over = _brake(connection, case, store_id, policy, now)
        if over:
            decision = {"decision": "manual", "reason": "brake_" + over}
    connection.execute(
        insert(db.approval_policy_observations)
        .values(
            proposal_id=proposal["id"],
            case_id=case_id,
            generation=case["generation"],
            store_id=store_id,
            version=policy["version"],
            created_at=now,
            **decision,
        )
        .on_conflict_do_nothing()
    )
    return decision


def record_human_review(connection, case, proposal, now):
    """Observe the proposal in the review transaction if staff beat the worker."""
    store_id = connection.scalar(
        sa.select(db.orders.c.store_id).where(db.orders.c.id == case["order_id"])
    )
    policy = current(connection, store_id)
    if policy["mode"] == "shadow":
        _record_observation(connection, case, store_id, policy, proposal, now)


def advance(connection, store_id, now=None):
    """Process at most one due confirmation or newly visible proposal."""
    _lock_policy(connection, store_id)
    policy = current(connection, store_id)
    now = clock(connection, now)
    pending = db.policy_confirmations
    due = (
        connection.execute(
            sa.select(pending)
            .where(
                pending.c.store_id == store_id,
                pending.c.status == "pending",
                sa.or_(pending.c.due_at <= now, pending.c.version != policy["version"]),
            )
            .order_by(pending.c.due_at)
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )
    if due:
        case = lock_case(connection, due["case_id"])
        due = (
            connection.execute(
                sa.select(pending).where(pending.c.review_id == due["review_id"]).with_for_update()
            )
            .mappings()
            .one()
        )
        if due["status"] != "pending":
            return None
        actor = f"policy:{due['version']}"
        if (
            policy["mode"] != "on"
            or policy["version"] != due["version"]
            or case["status"] != "approved"
            or case["approval_id"] != due["review_id"]
        ):
            _cancel(connection, due, actor, "policy_or_proposal_changed", now)
            return {"event": "policy_approval_cancelled", "case_id": case["id"]}
        operation_id = connection.scalar(
            sa.select(db.reviews.c.operation_id).where(db.reviews.c.id == due["review_id"])
        )
        result = execute(connection, case["id"], operation_id, now, policy_actor=actor)
        status = "confirmed" if result["status"] == "verified" else "cancelled"
        connection.execute(
            pending.update().where(pending.c.review_id == due["review_id"]).values(status=status)
        )
        event(
            connection,
            case["id"],
            "policy_confirmation",
            {
                "actor": actor,
                "operation_id": operation_id,
                "status": status,
                "review_id": due["review_id"],
            },
            now,
        )
        return {"event": "policy_confirmation", "case_id": case["id"], "status": status}

    if policy["mode"] == "off":
        return None
    cases = db.cases
    observations = db.approval_policy_observations
    case_id = connection.scalar(
        sa.select(cases.c.id)
        .join(db.orders, db.orders.c.id == cases.c.order_id)
        .where(
            db.orders.c.store_id == store_id,
            sa.or_(
                sa.and_(cases.c.status == "awaiting_review", cases.c.proposal_id.is_not(None)),
                sa.and_(
                    policy["mode"] == "shadow",
                    cases.c.status.in_(("blocked", "needs_review")),
                    cases.c.generation > 0,
                    ~sa.exists(
                        sa.select(db.adaptive_runs.c.id).where(
                            db.adaptive_runs.c.case_id == cases.c.id,
                            db.adaptive_runs.c.generation == cases.c.generation,
                            db.adaptive_runs.c.state == "active",
                        )
                    ),
                ),
            ),
            ~sa.exists(
                sa.select(observations.c.proposal_id).where(
                    observations.c.case_id == cases.c.id,
                    observations.c.generation == cases.c.generation,
                    observations.c.version == policy["version"],
                    observations.c.store_id == store_id,
                )
            ),
        )
        .order_by(cases.c.updated_at, cases.c.id)
        .limit(1)
        .with_for_update(of=cases, skip_locked=True)
    )
    if case_id is None:
        return None
    case = lock_case(connection, case_id)
    if case["status"] != "awaiting_review":
        decision = {"decision": "manual", "reason": "no_reviewable_proposal"}
        connection.execute(
            insert(observations)
            .values(
                case_id=case_id,
                generation=case["generation"],
                store_id=store_id,
                version=policy["version"],
                created_at=now,
                **decision,
            )
            .on_conflict_do_nothing()
        )
        return {"event": "policy_evaluated", "case_id": case_id, **decision}
    proposal = load_proposal(connection, case["proposal_id"])
    decision = _record_observation(connection, case, store_id, policy, proposal, now)
    if decision["decision"] == "approve":
        actor = f"policy:{policy['version']}"
        amount = _item_value(connection, case, now)
        approved = review_case(
            connection,
            case_id,
            case["generation"],
            proposal["id"],
            proposal["content_hash"],
            "approve",
            now,
            actor=actor,
        )
        if approved.get("approval"):
            approval_brakes.record_approval(
                connection,
                store_id,
                case_id,
                approved["approval"]["id"],
                approval_brakes.customer_key(connection, case["order_id"]),
                amount,
                now,
            )
            due_at = now + timedelta(minutes=policy["rules"]["undo_minutes"])
            connection.execute(
                pending.insert().values(
                    review_id=approved["approval"]["id"],
                    case_id=case_id,
                    store_id=store_id,
                    version=policy["version"],
                    due_at=due_at,
                    status="pending",
                )
            )
            event(
                connection,
                case_id,
                "policy_approval_pending",
                {
                    "actor": actor,
                    "due_at": due_at.isoformat(),
                    "review_id": approved["approval"]["id"],
                    "proposal_hash": proposal["content_hash"],
                },
                now,
            )
    return {"event": "policy_evaluated", "case_id": case_id, **decision}

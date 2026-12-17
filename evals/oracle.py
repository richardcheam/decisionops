"""Independent evaluation expectations for the fictional merchant's written policy.

The oracle consumes the fixture inputs and imports no DecisionOps decision code.
A recommendation alone must leave the approval, operation and inventory effects at zero.
"""

EFFECTS = {"approvals": 0, "operations": 0, "stock_reservations": 0}
# The fictional merchant's written automation rule, kept here apart from the product's own configuration: a
# confirmed-loss claim whose resolution is a replacement, worth at most this much, may be approved without staff.
AUTO_LIMIT_MINOR = 3000


def legacy_outcome(rows, request, fault):
    """Evaluate the preserved whole-parcel replacement rubric against source rows."""
    if fault == "staff_escalate_before_publication":
        return "stale"
    if fault in {"conflicting_payment_projection", "missing_policy_projection"}:
        return "review"
    ordered, shipped, items = rows["ordered"], rows["shipped"], request["items"]
    if not rows["shipment_bound"]:
        return "review"
    if not items.keys() <= ordered.keys():
        return "blocker"
    if shipped != ordered or items != ordered:
        return "review"
    paid = rows["payment"]
    stock = rows["stock"]
    if (
        paid == "pending"
        or rows["policy"] is False
        or any(
            stock.get(variant) is not None and stock[variant] < qty
            for variant, qty in items.items()
        )
    ):
        return "blocker"
    compensated = sum(
        min(qty, rows["compensation"].get(variant, 0)) for variant, qty in items.items()
    )
    if compensated:
        return "blocker" if compensated == sum(items.values()) else "review"
    if (
        paid != "paid"
        or rows["policy"] is None
        or not rows["history_complete"]
        or rows["carrier"] != "lost"
        or not rows["fresh"]
        or not items.keys() <= stock.keys()
    ):
        return "review"
    return "propose"


REASONS = {
    "payment": {
        "unpaid": "payment_not_paid",
        "missing": "payment_missing",
        "conflicting": "payment_conflict",
    },
    "fulfilment": {
        "partial": "partial_shipment",
        "wrong_variant": "item_scope_mismatch",
        "wrong_shipment": "shipment_scope_mismatch",
    },
    "history": {
        "prior_replacement": "already_compensated",
        "partial": "partial_compensation",
        "incomplete": "history_incomplete",
    },
    "policy": {"denies": "policy_refused", "missing": "policy_missing"},
}
BLOCKERS = {"payment_not_paid", "already_compensated", "policy_refused"}


def expected(setup):
    """Choose a preferred resolution using procurement and support priorities."""
    claim = setup["claim"]
    reason = next(
        (choices[setup[field]] for field, choices in REASONS.items() if setup[field] in choices),
        None,
    )
    if reason is None:
        carrier = setup["carrier"]
        reasons = {
            "conflict": "carrier_events_conflict",
            "outage": "carrier_unavailable",
            "unknown": "tracking_unknown",
            "stale_lost": "carrier_update_stale",
        }
        reason = reasons.get(carrier)
        if reason is None and claim == "not_received" and carrier != "fresh_lost":
            reason = "loss_unconfirmed"
        if reason is None and claim == "very_late" and carrier != "in_transit":
            reason = "in_transit_unconfirmed"
        if reason is None and claim in {"damaged", "wrong_item", "missing_item"}:
            if carrier != "delivered":
                reason = "delivery_unconfirmed"
            elif not setup["staff_verified"]:
                reason = "item_issue_unverified"
    allowed = []
    if reason is None:
        if claim == "very_late":
            allowed = ["wait_and_recheck", "voucher"]
        elif setup["stock"] == "available":
            allowed = ["replace", "refund"]
        else:
            allowed = ["refund"]
    return {
        "state": "ready" if allowed else "blocked" if reason in BLOCKERS else "review",
        "reason": "proposal_ready" if allowed else reason,
        "allowed": allowed,
        "preferred": allowed[0] if allowed else None,
        "effects": EFFECTS.copy(),
    }


def automatable(setup, outcome):
    """True when the written policy lets a clear, low-value, confirmed-loss replacement skip staff."""
    value = setup.get("unit_price_minor", 2500) * setup.get("units", 1)
    return (
        setup["claim"] == "not_received"
        and outcome["preferred"] == "replace"
        and value <= AUTO_LIMIT_MINOR
    )

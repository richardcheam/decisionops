"""Deterministic eligibility for the fictional shop's resolution catalogue.

Facts must come from scoped business evidence or authenticated staff verification.
Customer statements and model findings do not establish these facts.
"""

POLICY_VERSION = "maison-paris-resolution-v1"

CLAIM_EVIDENCE = {
    "not_received": ("loss_confirmed",),
    "damaged": ("delivered", "damage_photo_verified"),
    "wrong_item": ("delivered", "wrong_item_verified"),
    "missing_item": ("delivered", "multi_item_order", "item_missing_verified"),
    "very_late": ("past_late_threshold", "in_transit"),
}

OPTION_ORDER = {
    "not_received": ("replace", "refund"),
    "damaged": ("replace", "refund"),
    "wrong_item": ("replace", "refund"),
    "missing_item": ("replace", "refund"),
    "very_late": ("wait_and_recheck", "voucher"),
}

COMMON_EVIDENCE = ("paid", "shipped", "quantities_valid", "no_previous_compensation")
OPTION_EVIDENCE = {
    "replace": ("stock_available",),
    "refund": (),
    "voucher": ("no_prior_voucher",),
    "wait_and_recheck": ("no_pending_recheck",),
}
MAX_ITEM_QUANTITY = 3
MAX_COMPENSABLE_EUR_MINOR = 15_000
VOUCHER_EUR_MINOR = 500
RECHECK_AFTER_HOURS = 24


def assess_options(claim_type, facts, *, quantity, item_value_minor, currency):
    """Return policy-ordered eligible actions and reasons for excluding actions."""
    if claim_type not in CLAIM_EVIDENCE:
        return {"allowed": [], "excluded": {"case": ["unsupported_claim_type"]}}

    common = []
    if facts.get("evidence_conflict") is not False:
        common.append("evidence_conflict_or_unknown")
    if type(quantity) is not int or not 1 <= quantity <= MAX_ITEM_QUANTITY:
        common.append("quantity_outside_policy")
    if (
        currency != "EUR"
        or type(item_value_minor) is not int
        or not 1 <= item_value_minor <= MAX_COMPENSABLE_EUR_MINOR
    ):
        common.append("value_outside_policy")

    allowed = []
    excluded = {}
    for action in OPTION_ORDER[claim_type]:
        requirements = COMMON_EVIDENCE + CLAIM_EVIDENCE[claim_type] + OPTION_EVIDENCE[action]
        reasons = common + [fact for fact in requirements if facts.get(fact) is not True]
        if (
            action == "voucher"
            and type(item_value_minor) is int
            and item_value_minor < VOUCHER_EUR_MINOR
        ):
            reasons.append("voucher_exceeds_item_value")
        if reasons:
            excluded[action] = reasons
            continue
        option = {"action": action}
        if action == "refund":
            option["amount_minor"] = item_value_minor
        elif action == "voucher":
            option["amount_minor"] = VOUCHER_EUR_MINOR
        elif action == "wait_and_recheck":
            option["recheck_after_hours"] = RECHECK_AFTER_HOURS
        allowed.append(option)
    return {"allowed": allowed, "excluded": excluded}

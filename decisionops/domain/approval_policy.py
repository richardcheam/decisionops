"""Evaluate and summarize deterministic approval policy decisions."""

from math import sqrt

from decisionops.domain.eligibility import REQUIREMENTS

SUPPORTED_AUTOMATION = {("not_received", "replace"), ("not_received", "refund")}


def evaluate(
    policy,
    *,
    claim_type,
    action,
    facts,
    amount_minor,
    currency,
    conflict,
    model_only,
    unavailable=(),
):
    """Report a policy disposition from independently verified proposal inputs."""
    if policy["mode"] == "off":
        return {"decision": "manual", "reason": "policy_off"}
    if unavailable:
        # Fail closed: a safety check the shop connection cannot make is never assumed to pass.
        return {
            "decision": "manual",
            "reason": "check_unavailable",
            "unavailable": list(unavailable),
        }
    if conflict is not False:
        return {"decision": "manual", "reason": "evidence_conflict_or_unknown"}
    if model_only is not False:
        return {"decision": "manual", "reason": "model_only_or_unverified_evidence"}
    if (claim_type, action) not in SUPPORTED_AUTOMATION or action not in policy["actions"]:
        return {"decision": "manual", "reason": "resolution_outside_policy"}
    if (
        currency != "EUR"
        or type(amount_minor) is not int
        or not 1 <= amount_minor <= policy["limit_minor"]
    ):
        return {"decision": "manual", "reason": "value_outside_policy"}
    if any(facts.get(requirement) is not True for requirement in REQUIREMENTS):
        return {"decision": "manual", "reason": "conditions_not_met"}
    return {
        "decision": "would_approve" if policy["mode"] == "shadow" else "approve",
        "reason": "all_conditions_met",
    }


def shadow_statistics(observations):
    """Return exact counts and the 95% Wilson interval for reviewed shadow records."""
    paired = [row for row in observations if row["human"] in {"approve", "reject"}]
    agreed = sum(
        (row["policy"] == "would_approve") == (row["human"] == "approve") for row in paired
    )
    unsafe = sum(row["policy"] == "would_approve" and row["human"] == "reject" for row in paired)
    count = len(paired)
    if not count:
        return {"reviewed": 0, "agreed": 0, "unsafe": 0, "agreement": None, "interval_95": None}
    rate = agreed / count
    z = 1.959963984540054
    scale = 1 + z * z / count
    center = (rate + z * z / (2 * count)) / scale
    margin = z * sqrt(rate * (1 - rate) / count + z * z / (4 * count * count)) / scale
    return {
        "reviewed": count,
        "agreed": agreed,
        "unsafe": unsafe,
        "agreement": rate,
        "interval_95": [max(0, center - margin), min(1, center + margin)],
    }


def activation_blockers(statistics):
    """Explain why a shadow report is not ready to activate."""
    if statistics["reviewed"] == 0:
        return ["no_reviewed_shadow_decisions"]
    if statistics["unsafe"]:
        return ["unsafe_shadow_approvals"]
    return []


def authorize_mode_change(current, new_mode, statistics, *, override_reason=None):
    """Validate a manager's requested mode before an audited settings write."""
    if new_mode not in {"off", "shadow", "on"}:
        raise ValueError("Invalid approval policy mode")
    if current == new_mode or new_mode != "on":
        return {"override_reason": None, "blockers": []}
    blockers = activation_blockers(statistics)
    reason = override_reason.strip() if isinstance(override_reason, str) else ""
    if blockers and not 1 <= len(reason) <= 500:
        raise ValueError("Activation needs clean shadow results or a recorded manager override")
    return {"override_reason": reason if blockers else None, "blockers": blockers}

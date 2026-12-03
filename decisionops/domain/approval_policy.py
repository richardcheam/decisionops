"""Evaluate and summarize deterministic approval policy decisions."""

from math import sqrt

from decisionops.domain.eligibility import REQUIREMENTS

SUPPORTED_AUTOMATION = {("not_received", "replace"), ("not_received", "refund")}


def evaluate(policy, *, claim_type, action, facts, amount_minor, currency, conflict, model_only):
    """Report a policy disposition from independently verified proposal inputs."""
    if policy["mode"] == "off":
        return {"decision": "manual", "reason": "policy_off"}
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

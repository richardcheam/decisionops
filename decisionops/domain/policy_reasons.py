"""One plain sentence for every reason the approval policy sends a case to a person.

Staff see these in the case card, the batch card and the Copilot's reply. The wording is fixed text
we wrote, chosen by the policy's own reason code; a model never writes it. An unknown code still
gets a safe sentence, never the raw code.
"""

REASONS = {
    "policy_off": "The approval policy is off, so a person approves every case.",
    "check_unavailable": "Needs a person: a safety check cannot be made through this shop connection.",
    "evidence_conflict_or_unknown": "Needs a person: the delivery records disagree or are incomplete.",
    "model_only_or_unverified_evidence": "Needs human: model-read evidence. A condition rests on something a model read, not on a record or a code check.",
    "resolution_outside_policy": "Needs a person: this kind of resolution is outside what the policy may approve.",
    "value_outside_policy": "Needs a person: the amount is above the policy limit or not in euros.",
    "conditions_not_met": "Needs a person: not every condition is met or checked yet.",
    "proposal_or_evidence_changed": "Needs a person: the proposal or its evidence changed, so it was not approved automatically.",
    "no_reviewable_proposal": "Needs a person: there is no proposal ready to approve.",
    "all_conditions_met": "Every condition is met.",
    "brake_daily_count": "Needs a person: the policy paused itself, the daily approval count was reached.",
    "brake_daily_total": "Needs a person: the policy paused itself, the daily approval total was reached.",
    "brake_customer_cap": "Needs a person: the policy paused itself, this customer reached the daily cap.",
    "brake_staff_undo_rate": "Needs a person: the policy paused itself, staff undid several automatic approvals.",
    "brake_rate_spike": "Needs a person: the policy paused itself, automatic approvals came faster than usual.",
}
FALLBACK = "Needs a person: the policy did not approve this case automatically."


def plain(reason, unavailable_notice=None):
    """The sentence for a policy reason; the shop-connection notice replaces the generic one."""
    if reason == "check_unavailable" and unavailable_notice:
        return "Needs a person: " + unavailable_notice[:1].lower() + unavailable_notice[1:]
    return REASONS.get(reason, FALLBACK)

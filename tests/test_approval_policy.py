from decisionops.domain.approval_policy import evaluate, shadow_statistics
from decisionops.domain.eligibility import REQUIREMENTS


def test_policy_requires_authoritative_current_conditions():
    policy = {"mode": "shadow", "actions": ["replace", "refund"], "limit_minor": 3000}
    evidence = {
        "claim_type": "not_received",
        "action": "replace",
        "facts": dict.fromkeys(REQUIREMENTS, True),
        "amount_minor": 2900,
        "currency": "EUR",
        "conflict": False,
        "model_only": False,
    }
    assert evaluate(policy, **evidence)["decision"] == "would_approve"
    assert evaluate({**policy, "mode": "on"}, **evidence)["decision"] == "approve"
    for change in (
        {"conflict": True},
        {"conflict": None},
        {"model_only": True},
        {"model_only": None},
        {"action": "voucher"},
        {"amount_minor": 3001},
        {"facts": {}},
    ):
        assert evaluate(policy, **{**evidence, **change})["decision"] == "manual"


def test_shadow_dashboard_separates_mismatches_and_unsafe_approvals():
    observations = [
        {"policy": "would_approve", "human": "approve"},
        {"policy": "manual", "human": "reject"},
        {"policy": "would_approve", "human": "reject"},
        {"policy": "manual", "human": None},
    ]
    result = shadow_statistics(observations)
    assert (result["reviewed"], result["agreed"], result["unsafe"]) == (3, 2, 1)
    assert result["interval_95"][0] < result["agreement"] < result["interval_95"][1]
    assert shadow_statistics([])["interval_95"] is None


def test_activation_requires_reviewed_shadow_results_or_an_audited_override():
    import pytest

    from decisionops.domain.approval_policy import authorize_mode_change

    for statistics in ({"reviewed": 0, "unsafe": 0}, {"reviewed": 4, "unsafe": 1}):
        with pytest.raises(ValueError, match="shadow"):
            authorize_mode_change("shadow", "on", statistics)
        override = authorize_mode_change(
            "shadow", "on", statistics, override_reason="Manager reviewed the four trial cases"
        )
        assert override["override_reason"]
        assert override["blockers"]
    assert authorize_mode_change("shadow", "on", {"reviewed": 4, "unsafe": 0}) == {
        "override_reason": None,
        "blockers": [],
    }


def test_a_repeat_claimer_is_never_auto_approved_even_with_the_policy_on():
    policy = {"mode": "on", "actions": ["replace", "refund"], "limit_minor": 3000}
    facts = {**dict.fromkeys(REQUIREMENTS, True), "no_repeat_claimer": False}
    evidence = {
        "claim_type": "not_received",
        "action": "replace",
        "facts": facts,
        "amount_minor": 2900,
        "currency": "EUR",
        "conflict": False,
        "model_only": False,
    }
    assert evaluate(policy, **evidence) == {"decision": "manual", "reason": "conditions_not_met"}
    # Unknown history is manual too, and so is a fact that was never read.
    assert (
        evaluate(policy, **{**evidence, "facts": {**facts, "no_repeat_claimer": None}})["decision"]
        == "manual"
    )
    missing = {k: v for k, v in facts.items() if k != "no_repeat_claimer"}
    assert evaluate(policy, **{**evidence, "facts": missing})["decision"] == "manual"


def test_damaged_item_claims_always_go_to_a_person_whatever_a_photo_reading_says():
    """Damage readings are assistive: no damage claim type is ever automated."""
    policy = {"mode": "on", "actions": ["replace", "refund"], "limit_minor": 3000}
    for claim_type in ("damaged", "damaged_item", "wrong_item"):
        for action in ("replace", "refund"):
            verdict = evaluate(
                policy,
                claim_type=claim_type,
                action=action,
                facts=dict.fromkeys(REQUIREMENTS, True),
                amount_minor=1000,
                currency="EUR",
                conflict=False,
                model_only=False,
            )
            assert verdict == {"decision": "manual", "reason": "resolution_outside_policy"}


def test_a_check_the_shop_cannot_make_is_never_assumed_to_pass():
    policy = {"mode": "on", "actions": ["replace", "refund"], "limit_minor": 3000}
    evidence = {
        "claim_type": "not_received",
        "action": "replace",
        "facts": dict.fromkeys(REQUIREMENTS, True),
        "amount_minor": 2900,
        "currency": "EUR",
        "conflict": False,
        "model_only": False,
    }
    assert evaluate(policy, **evidence)["decision"] == "approve"
    blocked = evaluate(policy, **evidence, unavailable=["compensations"])
    assert blocked == {
        "decision": "manual",
        "reason": "check_unavailable",
        "unavailable": ["compensations"],
    }
    shadow = evaluate({**policy, "mode": "shadow"}, **evidence, unavailable=["payment"])
    assert shadow["decision"] == "manual"
    assert evaluate({**policy, "mode": "off"}, **evidence, unavailable=["payment"])["reason"] == (
        "policy_off"
    )

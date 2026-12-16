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
    assert authorize_mode_change("shadow", "on", {"reviewed": 50, "unsafe": 0}) == {
        "override_reason": None,
        "blockers": [],
    }


def test_the_policy_needs_fifty_reviewed_test_run_cases_and_no_unsafe_one(monkeypatch):
    import pytest

    from decisionops.domain.approval_policy import (
        DEFAULT_MINIMUM_REVIEWED,
        activation_blockers,
        authorize_mode_change,
        minimum_reviewed,
    )

    monkeypatch.delenv("COMMERCE_POLICY_MIN_REVIEWED", raising=False)
    assert DEFAULT_MINIMUM_REVIEWED == minimum_reviewed() == 50
    assert activation_blockers({"reviewed": 49, "unsafe": 0}) == [
        "too_few_reviewed_shadow_decisions"
    ]
    with pytest.raises(ValueError, match="shadow"):
        authorize_mode_change("shadow", "on", {"reviewed": 49, "unsafe": 0})
    assert activation_blockers({"reviewed": 50, "unsafe": 0}) == []
    assert authorize_mode_change("shadow", "on", {"reviewed": 50, "unsafe": 0})["blockers"] == []
    for reviewed in (50, 200):  # any unsafe case blocks, however many were reviewed
        assert activation_blockers({"reviewed": reviewed, "unsafe": 1}) == [
            "unsafe_shadow_approvals"
        ]
    assert activation_blockers({"reviewed": 10, "unsafe": 2}) == [
        "too_few_reviewed_shadow_decisions",
        "unsafe_shadow_approvals",
    ]
    assert activation_blockers({"reviewed": 0, "unsafe": 0}) == ["no_reviewed_shadow_decisions"]
    # A manager override with a recorded reason stays as it was, and is recorded.
    override = authorize_mode_change(
        "shadow", "on", {"reviewed": 49, "unsafe": 0}, override_reason="Reviewed the cases by hand"
    )
    assert override["override_reason"] and override["blockers"] == [
        "too_few_reviewed_shadow_decisions"
    ]


def test_the_minimum_is_an_operator_setting_with_safe_bounds(monkeypatch):
    import pytest

    from decisionops.domain.approval_policy import activation_blockers, minimum_reviewed

    monkeypatch.setenv("COMMERCE_POLICY_MIN_REVIEWED", "5")
    assert minimum_reviewed() == 5
    assert activation_blockers({"reviewed": 5, "unsafe": 0}) == []
    assert activation_blockers({"reviewed": 4, "unsafe": 0}) == [
        "too_few_reviewed_shadow_decisions"
    ]
    for bad in ("0", "-1", "1001", "many", "2.5"):
        monkeypatch.setenv("COMMERCE_POLICY_MIN_REVIEWED", bad)
        with pytest.raises(ValueError, match="COMMERCE_POLICY_MIN_REVIEWED"):
            minimum_reviewed()


def test_the_shadow_report_carries_the_minimum_and_the_rule_of_three(monkeypatch):
    from decisionops.domain.approval_policy import shadow_statistics

    monkeypatch.delenv("COMMERCE_POLICY_MIN_REVIEWED", raising=False)
    clean = [{"policy": "would_approve", "human": "approve"}] * 30
    report = shadow_statistics(clean)
    assert report["minimum_reviewed"] == 50 and report["unsafe_rate_below"] == 3 / 30
    unsafe = shadow_statistics([*clean, {"policy": "would_approve", "human": "reject"}])
    assert unsafe["unsafe_rate_below"] is None
    assert shadow_statistics([])["minimum_reviewed"] == 50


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

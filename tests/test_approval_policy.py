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

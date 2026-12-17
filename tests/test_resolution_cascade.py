from decisionops.domain.resolution_cascade import choose, summarize


def test_agreement_and_invalid_output_escalate_without_expanding_scope():
    votes = ["refund", "replace", "refund"]
    decision = summarize(votes, {"replace", "refund"})
    assert decision == ("refund", 2 / 3)
    assert choose(decision, "replace", ("replace", "refund"), 1) == ("replace", True)
    assert choose(decision, "replace", ("replace", "refund"), 2 / 3) == ("refund", False)
    invalid = summarize(["refund", "refund", "approve"], {"replace", "refund"})
    assert choose(invalid, "approve", ("replace", "refund"), 0.5) == ("replace", True)
    assert choose(decision, "refund", (), 0.5) == (None, False)


def test_measured_cascade_never_calls_models_for_an_ineligible_case(monkeypatch):
    from types import SimpleNamespace
    from evals.cascade import cascade

    monkeypatch.setattr(cascade, "populate", lambda *args: ("fictional", object()))
    monkeypatch.setattr(
        cascade, "assessment_for", lambda *args: {"facts": {"policy_permits": False}}
    )
    monkeypatch.setattr(
        cascade,
        "resolution_eligibility",
        lambda *args, **kwargs: {"claim_type": "not_received"},
    )
    monkeypatch.setattr(cascade, "reason_for", lambda *args: "policy_refused")

    def unexpected(*args, **kwargs):
        raise AssertionError("Ineligible data reached a model or proposal")

    monkeypatch.setattr(cascade, "permitted_resolutions", unexpected)
    monkeypatch.setattr(cascade, "BedrockEvidenceModel", unexpected)
    row = {
        "id": "test",
        "expected": {},
        "setup": {"claim": "not_received", "policy": "denies"},
    }
    result = cascade.measure(
        SimpleNamespace(), row, {"small": "a", "large": "b"}, None, None, "test"
    )
    assert result["trusted"] == {"actions": (), "state": "blocked", "reason": "policy_refused"}
    assert result["calls"] == {}


def test_selective_dispatch_spares_large_model_on_unanimous_scoped_choice(monkeypatch):
    from evals.cascade import cascade

    monkeypatch.setattr(cascade, "populate", lambda *args: ("fictional", object()))
    monkeypatch.setattr(
        cascade, "assessment_for", lambda *args: {"facts": {"policy_permits": True}}
    )
    monkeypatch.setattr(
        cascade, "resolution_eligibility", lambda *args, **kwargs: {"claim_type": "not_received"}
    )
    monkeypatch.setattr(
        cascade,
        "permitted_resolutions",
        lambda *args: {"allowed": [{"action": "replace"}, {"action": "refund"}]},
    )
    monkeypatch.setattr(cascade, "build_resolution_proposal", lambda *args: {"bound": True})
    observed = []

    class Model:
        latest_usage = None
        latest_cost = None
        raw_text = None

        def __init__(self, model, *args, **kwargs):
            observed.append(model)

        def extract_json(self, *args):
            return {"action": "replace"}

    monkeypatch.setattr(cascade, "BedrockEvidenceModel", Model)
    row = {
        "id": "test",
        "expected": {},
        "setup": {"claim": "not_received", "policy": "allows"},
    }
    result = cascade.measure(
        None,
        row,
        {"small": "a", "large": "b"},
        None,
        None,
        "test",
        selective={"small": "small", "threshold": 1.0},
    )
    assert observed == ["a", "a", "a"]
    assert result["decision"] == {"action": "replace", "confidence": 1.0, "escalated": False}


def test_policy_boundary_requires_second_tier_even_with_agreement():
    from decisionops.domain.resolution_cascade import boundary_review

    assert boundary_review(14999)
    assert boundary_review(15000)
    assert not boundary_review(15001)
    assert not boundary_review(6700)

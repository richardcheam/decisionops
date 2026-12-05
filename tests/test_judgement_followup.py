import pytest

from evals.judgement_followup_report import recovery_panel


def test_recovery_replaces_exactly_the_throttled_small_draws():
    bad = {"id": "a:small-1", "model": "small", "error": "ThrottlingException"}
    malformed = {"id": "a:small-2", "model": "small", "error": "JSONDecodeError"}
    large = {"id": "a:large", "model": "large", "error": None}
    original = [{"calls": {"small-1": bad, "small-2": malformed, "large": large}}]
    recovered = {"id": bad["id"], "call": {**bad, "error": None, "action": "replace"}}
    assert recovery_panel(original, [recovered])[0]["calls"] == {
        "small-1": recovered["call"],
        "small-2": malformed,
        "large": large,
    }
    assert original[0]["calls"]["small-1"]["error"] == "ThrottlingException"
    with pytest.raises(ValueError, match="exactly"):
        recovery_panel(original, [recovered, recovered])
    with pytest.raises(ValueError, match="identity or model"):
        recovery_panel(original, [{**recovered, "call": {**bad, "model": "other"}}])

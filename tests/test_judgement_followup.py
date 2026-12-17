import pytest

from evals.judgement.judgement_followup_report import recovery_panel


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


def test_mixed_jury_uses_the_same_preselected_draw_for_each_model():
    from evals.judgement.judgement_jury import mixed_panel, vote_counts

    base = {
        "id": "a",
        "tier": "unresolvable",
        "expected": {"best": "ask_person"},
        "calls": {"large": {"action": "ask_person"}},
    }
    one, two, three = [
        [
            {
                "case_id": "a",
                "id": f"{model}:a",
                "calls": {
                    "small-1": {"action": action, "model": model},
                    "small-2": {"action": "replace", "model": model},
                },
            }
        ]
        for model, action in (("x", "replace"), ("y", "ask_person"), ("z", None))
    ]
    panel = mixed_panel([base], [one, two, three], "small-1")
    assert [panel[0]["calls"][role]["action"] for role in ("small-1", "small-2", "small-3")] == [
        "replace",
        "ask_person",
        None,
    ]
    assert panel[0]["calls"]["large"] is base["calls"]["large"]
    assert vote_counts(panel)["incomplete"] == 1
    three[0]["calls"]["small-1"]["action"] = "replace"
    assert vote_counts(mixed_panel([base], [one, two, three], "small-1"))["different"] == 1

from decisionops.domain.judgement_cascade import HANDOFF, decision_path

OPTIONS = ("replace", "refund")


def test_rules_admit_one_option_without_models():
    assert decision_path(("refund",), [])["path"] == "rules"
    assert decision_path(("refund",), [])["action"] == "refund"
    assert decision_path((), [])["action"] is None


def test_unanimous_small_vote_can_rank_only_an_allowed_option():
    ready = decision_path(OPTIONS, ["replace"] * 3)
    assert (ready["action"], ready["path"]) == ("replace", "small")
    assert decision_path(OPTIONS, ["voucher"] * 3)["action"] is None


def test_large_disagreement_or_explicit_clarification_goes_to_staff():
    votes = ["replace", "replace", "refund"]
    assert decision_path(OPTIONS, votes, "refund")["path"] == "human"
    assert decision_path(OPTIONS, votes, "replace")["path"] == "large"
    assert decision_path(OPTIONS, votes, HANDOFF)["action"] is None
    human = decision_path(OPTIONS, [HANDOFF] * 3)
    assert human["path"] == "human"
    assert not human["escalated"]

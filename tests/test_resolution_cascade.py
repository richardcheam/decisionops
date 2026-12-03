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

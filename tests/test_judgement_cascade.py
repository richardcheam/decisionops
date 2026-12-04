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
    assert decision_path(OPTIONS, votes, "refund")["path"] == "ask_person"
    assert decision_path(OPTIONS, votes, "replace")["path"] == "large"
    assert decision_path(OPTIONS, votes, HANDOFF)["action"] is None
    human = decision_path(OPTIONS, [HANDOFF] * 3)
    assert human["path"] == "ask_person"
    assert not human["escalated"]


def test_read_only_wrapper_counts_calls_and_never_ranks_outside_options():
    from decisionops.chat.judgement import judged_recommendation

    replies = iter([1, 1, 2, 1])
    read = []

    def model(_instructions, inputs, schema, *, timeout):
        assert timeout <= 4
        assert inputs["customer_messages"] == ["I don't have a clear preference."]
        assert schema["properties"]["choice"]["maximum"] == 2
        read.append(next(replies))
        return {"choice": read[-1]}

    options = [{"action": option} for option in OPTIONS]
    result = judged_recommendation(options, ["I don't have a clear preference."], model, model)
    assert len(read) == 4
    assert (result["action"], result["path"]) == ("replace", "large")

    def unsafe(*_args, **_kwargs):
        return {"choice": 3}

    assert (
        judged_recommendation(options, ["Can you give me a voucher?"], unsafe, unsafe)["action"]
        is None
    )

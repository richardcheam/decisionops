from decisionops.chat.assistant import ask
from decisionops.chat.staff_reads import TOOLS


def test_grounding_and_read_only_tool_contract():
    replies = iter(
        [
            {"reads": [{"tool": "get_weekly_report"}]},
            {"text": "8 delivered.", "actions": []},
        ]
    )
    stages = []
    result = ask(
        lambda *args, **kwargs: next(replies),
        lambda name, argument: {"completed": 8},
        "How many parcels arrived?",
        progress=stages.append,
    )
    assert result == {"text": "8 delivered.", "actions": []}
    assert stages == ["Reading the weekly report"]
    for forbidden in ("approve", "execute", "investigate", "send"):
        assert not any(forbidden in tool for tool in TOOLS)


def test_hallucination_and_tool_exhaustion_fall_back():
    assert (
        ask(
            lambda *args, **kwargs: {"text": "200 delivered.", "actions": []},
            lambda *_: {"completed": 8},
            "How many?",
        )
        is None
    )
    called = []
    assert (
        ask(
            lambda *args, **kwargs: {"reads": [{"tool": "get_queue"}] * 5},
            lambda name, _: called.append(name) or {},
            "What's late?",
        )
        is None
    )
    assert called == []


def test_model_timeout_and_ungrounded_prose_fall_back():
    def unavailable(*args, **kwargs):
        raise TimeoutError

    assert ask(unavailable, lambda *_: {}, "Any news?") is None
    assert (
        ask(
            lambda *args, **kwargs: {"text": "The parcel shipped.", "actions": []},
            lambda *_: {},
            "What's the status?",
        )
        is None
    )


def test_grounding_rejects_order_amount_date_and_autonomous_action():
    for false_claim in (
        "Order #FR-99123 is lost.",
        "The refund is €49.99.",
        "It arrived on 28 Nov.",
    ):
        replies = iter([{"reads": [{"tool": "get_case"}]}, {"text": false_claim, "actions": []}])
        assert (
            ask(lambda *a, **k: next(replies), lambda *_: {"order": "#FR-10482"}, "What happened?")
            is None
        )
    replies = iter([{"reads": [{"tool": "get_case"}]}, {"text": "Ready.", "actions": ["approve"]}])
    assert ask(lambda *a, **k: next(replies), lambda *_: {"status": "ready"}, "Approve it.") is None


def test_echoed_request_falls_back():
    replies = iter(
        [
            {"reads": [{"tool": "get_weekly_report"}]},
            {"text": "Count the active parcels please?", "actions": []},
        ]
    )
    reasons = []
    assert (
        ask(
            lambda *args, **kwargs: next(replies),
            lambda *_: {"open": 11},
            "Count the active parcels please.",
            stopped=reasons.append,
        )
        is None
    )
    assert reasons == ["echoed_request"]


def test_frozen_questions_satisfy_the_scripted_contract():
    import json
    from evals.copilot.staff_assistant import FROZEN, run

    cases = [json.loads(line) for line in FROZEN.read_text().splitlines()]
    assert len(cases) == 50
    assert all(run(None, case)["expected_fact_match"] for case in cases)


def test_progress_is_streamed_before_the_reply():
    from decisionops.chat.stream import _live_reply

    def reply(progress):
        progress("Reading the weekly report")
        return {"text": "8 parcels arrived."}

    events = _live_reply(reply)
    assert next(events) == 'event: progress\ndata: "Reading the weekly report"\n\n'
    try:
        next(events)
    except StopIteration as result:
        assert result.value == {"text": "8 parcels arrived."}
    else:
        raise AssertionError("Expected the reply as the stream result")


def test_trace_closes_and_keeps_real_tool_name(monkeypatch):
    from decisionops.agents.observability import SafeTracer
    from decisionops.chat import assistant

    records = []
    trace = SafeTracer(enabled=True, sink=records.append)
    monkeypatch.setattr(assistant, "configured_tracer", lambda: trace)
    replies = iter(
        [
            {"reads": [{"tool": "get_weekly_report"}]},
            {"text": "8 parcels arrived.", "actions": []},
        ]
    )
    assert ask(
        lambda *args, **kwargs: next(replies),
        lambda *_: {"completed": 8},
        "What arrived?",
        trace_id="traced-staff-turn",
    )
    assert trace.flush()
    assert records[0]["event"] == "start" and records[-1]["event"] == "stop"
    assert any(row.get("tool") == "get_weekly_report" for row in records)


def test_policy_response_cites_only_text_returned_by_scoped_read():
    from decisionops.chat.assistant import ask

    def plan(*args, **kwargs):
        return {"reads": [{"tool": "search_policy", "argument": "confirmed loss"}]}

    citations = [{"clause_id": "store.en.v100.policy.3.1", "text": "The parcel must be lost."}]

    def read(tool, argument):
        assert (tool, argument) == ("search_policy", "confirmed loss")
        return {"citations": citations}

    answer = ask(plan, read, "What does this policy require?")
    assert answer["text"] == "The parcel must be lost. [store.en.v100.policy.3.1]"
    assert answer["actions"] == []
    refused = ask(plan, lambda *_: {"citations": []}, "Does the shop insure pets?")
    assert refused["text"] == "No policy covers this."


def test_policy_query_rewrite_is_limited_to_followup_turns():
    from decisionops.chat.staff_reads import is_policy_followup, rewrite_policy_query

    prior = "How many replacement items does the shop policy allow?"
    direct = "Where is the parcel?"
    assert not is_policy_followup(direct)
    assert rewrite_policy_query(direct) == direct
    assert is_policy_followup("Et si le colis est perdu ?")
    assert rewrite_policy_query("Et si le colis est perdu ?", prior) == (
        "Et si le colis est perdu (policy context: How many replacement items does the shop policy allow)?"
    )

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

"""The Copilot's model chain (Devstral, then Nova Micro, then the fixed wording): same checks whichever model answers."""

# ruff: noqa: F811

import pytest
from test_copilot import MANAGER, copilot_app  # noqa: F401
from test_grounded_turns import queue_reply, turn

from decisionops.chat import fallback
from decisionops.chat.fallback import FallbackModel

DEVSTRAL, MICRO = "mistral.devstral-2-123b", "eu.amazon.nova-micro-v1:0"


class Chat:
    """A fake chat model: `behaviour` is called with the request and returns a result or raises."""

    def __init__(self, model, behaviour):
        self.model, self.behaviour, self.calls = model, behaviour, 0

    def extract_json(self, prompt, payload, schema, **options):
        self.calls += 1
        return self.behaviour(prompt, payload, schema)


def good(prompt, payload, schema):
    if "FACTS" in payload:
        return {"reply": queue_reply(payload["FACTS"])}
    return {"tools": [], "target": None}


def broken(prompt, payload, schema):
    raise ValueError("Bedrock unavailable")


def test_the_first_model_answers_and_the_second_is_not_called():
    first, second = Chat(DEVSTRAL, good), Chat(MICRO, good)
    chain = FallbackModel([first, second])
    fallback.reset()
    assert chain.extract_json("p", {}, {}) == {"tools": [], "target": None}
    assert (first.calls, second.calls) == (1, 0)
    assert fallback.answered_by() == (DEVSTRAL, ())
    assert chain.model == DEVSTRAL  # the Copilot prices and picks its loop mode by the first model


def test_a_failure_moves_on_to_the_next_model_and_says_so():
    first, second = Chat(DEVSTRAL, broken), Chat(MICRO, good)
    chain = FallbackModel([first, second])
    fallback.reset()
    chain.extract_json("p", {}, {})
    assert (first.calls, second.calls) == (1, 1)
    assert fallback.answered_by() == (MICRO, (DEVSTRAL,))


@pytest.mark.parametrize(
    "problem", [ValueError("Public model budget unavailable"), TimeoutError(), RuntimeError("x")]
)
def test_any_kind_of_failure_falls_back(problem):
    def fail(prompt, payload, schema):
        raise problem

    chain = FallbackModel([Chat(DEVSTRAL, fail), Chat(MICRO, good)])
    fallback.reset()
    assert chain.extract_json("p", {}, {})
    assert fallback.answered_by()[0] == MICRO


def test_when_every_model_fails_the_error_reaches_the_caller():
    chain = FallbackModel([Chat(DEVSTRAL, broken), Chat(MICRO, broken)])
    fallback.reset()
    with pytest.raises(ValueError):
        chain.extract_json("p", {}, {})
    assert fallback.answered_by() == (None, (DEVSTRAL, MICRO))


def test_an_empty_chain_is_refused():
    with pytest.raises(ValueError):
        FallbackModel([])


def test_in_a_real_turn_the_second_model_writes_the_reply_and_the_panel_says_so(copilot_app):
    engine, api = copilot_app
    chain = FallbackModel([Chat(DEVSTRAL, broken), Chat(MICRO, good)])
    _, reply = turn(engine, api, "is there anything else?", chain.extract_json)
    assert reply["grounding"]["used"] == "model"
    assert reply["grounding"]["model"] == MICRO and reply["grounding"]["fell_back_from"] == [
        DEVSTRAL
    ]
    step = next(s for s in reply["activity"] if s["who"] == "Reply check")
    assert "Nova Micro answered after Devstral failed" in step["what"]


def test_a_reply_from_the_fallback_model_is_checked_like_any_other(copilot_app):
    engine, api = copilot_app

    def invents(prompt, payload, schema):
        return (
            {"reply": "There are 999 open cases."}
            if "FACTS" in payload
            else {"tools": [], "target": None}
        )

    chain = FallbackModel([Chat(DEVSTRAL, broken), Chat(MICRO, invents)])
    _, reply = turn(engine, api, "is there anything else?", chain.extract_json)
    assert reply["grounding"]["used"] == "template" and reply["grounding"]["reason"] == "rejected"
    assert "999" not in reply["text"]


def test_when_both_models_fail_the_turn_uses_the_fixed_wording(copilot_app):
    engine, api = copilot_app
    chain = FallbackModel([Chat(DEVSTRAL, broken), Chat(MICRO, broken)])
    _, reply = turn(engine, api, "is there anything else?", chain.extract_json)
    assert reply["grounding"]["used"] == "template" and reply["text"]
    assert reply["grounding"]["model"] is None
    assert reply["grounding"]["fell_back_from"] == [DEVSTRAL, MICRO]


def test_the_fallback_never_adds_a_tool_the_person_did_not_ask_for(copilot_app):
    engine, api = copilot_app

    def pushy(prompt, payload, schema):
        if "FACTS" in payload:
            return {"reply": "Done."}
        return {
            "tools": [{"tool": "prepare_batch"}, {"tool": "investigate_case"}],
            "target": "FR-10501",
        }

    chain = FallbackModel([Chat(DEVSTRAL, broken), Chat(MICRO, pushy)])
    _, reply = turn(engine, api, "what is going on?", chain.extract_json)
    # Without the person's own words to start work, a model's proposal is only an offer: nothing starts.
    assert "Investigation started" not in (reply["text"] or "")
    assert not any(
        card.get("batch_id") for card in reply["cards"]
    )  # a batch card without an id is only the offer


def test_the_reply_model_never_replaces_the_model_that_runs_investigations(copilot_app):
    """Found by the live gate: the chain's model (Devstral) reached `enqueue` as the investigation's model, so the graph
    saw a model other than its own metered one and quietly used the mock specialist for every decision."""
    import sqlalchemy as sa

    from decisionops.chat import copilot
    from decisionops.store import schema as db

    engine, api = copilot_app
    identity = api.post("/api/conversations", json={}, headers=MANAGER).json()["id"]
    with engine.begin() as c:
        row = dict(
            c.execute(sa.select(db.conversations).where(db.conversations.c.id == identity))
            .mappings()
            .one()
        )
        both = copilot.Context(
            c,
            engine,
            row,
            "hello",
            "r",
            role="approver",
            mode="llm",
            model_name="eu.amazon.nova-micro-v1:0",
            reply_model="mistral.devstral-2-123b",
        )
        plain = copilot.Context(
            c,
            engine,
            row,
            "hello",
            "r",
            role="approver",
            mode="llm",
            model_name="eu.amazon.nova-micro-v1:0",
        )
    assert (both.model_name, both.reply_model) == (
        "eu.amazon.nova-micro-v1:0",
        "mistral.devstral-2-123b",
    )
    assert plain.reply_model == plain.model_name == "eu.amazon.nova-micro-v1:0"
    assert copilot.loop_mode(both.reply_model) == "free"
    assert copilot.loop_mode(both.model_name) == "gate"

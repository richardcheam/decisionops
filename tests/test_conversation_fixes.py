"""Three misses of the held-out Copilot conversations, fixed in the router and the turn (labelled: the held-out set is no
longer held out for these three). Pure checks need no database; the conversation check runs the real turn code."""

import os

import pytest

from decisionops.chat import guide, intent

DATABASE = os.environ.get("COMMERCE_TEST_DATABASE_URL")


def planner(plans):
    """A fake planning model: the plan for each message; any other model call fails, so replies use the fixed wording."""
    from decisionops.chat.planner import CHOICE_PROMPT

    def extract(instruction, payload, schema, **limits):
        if instruction == CHOICE_PROMPT and payload["message"] in plans:
            return plans[payload["message"]]
        raise RuntimeError("no other model call in this test")

    return extract


@pytest.mark.skipif(not DATABASE, reason="needs the test database")
@pytest.mark.parametrize(
    "text",
    [
        "So, you can handle lost-parcel cases?",
        "you can deal with late parcels?",
        "Alors vous pouvez traiter les colis perdus ?",
    ],
)
def test_a_question_about_what_the_assistant_can_do_is_the_planners_choice_and_shows_the_fixed_card(
    text,
):
    from evals.copilot.session import session

    plans = {text: {"tools": [], "help": "capabilities"}}
    with session(DATABASE, extract=planner(plans)) as (Conversation, _engine):
        reply = Conversation().say(text)
    assert reply["guide"] == "capabilities" and reply["tools"] == []
    assert [c["type"] for c in reply["cards"]] == ["capabilities"]


@pytest.mark.parametrize(
    "text",
    [
        "handle the simple lost parcels",
        "can you look into FR-10507?",
        "traite les colis perdus simples",
        "investigate FR-10501",
    ],
)
def test_requests_to_do_the_work_are_not_taken_for_questions_about_ability(text):
    assert guide.recognise(text) is None


def test_replies_from_customers_in_french_means_the_drafts_even_when_a_model_proposes_evidence():
    asked = "Quelles sont les réponses des clients pour FR-10508 ?"
    tools, start, how = intent.decide(asked, ["get_case_evidence"], "FR-10508")
    assert tools[0] == "draft_customer_reply" and start is False
    assert intent.decide("montre les preuves pour FR-10508", ["get_case_evidence"], "FR-10508")[
        0
    ] == ["get_case_evidence"]
    # the rules alone reach the same answer
    assert intent.classify(asked).tools[0] == "draft_customer_reply"


@pytest.mark.skipif(not DATABASE, reason="needs the test database")
def test_a_read_question_without_an_order_is_about_the_case_in_focus_and_never_starts_anything():
    from evals.copilot.session import session

    plans = {
        "what is wrong with FR-10508?": {
            "tools": [{"tool": "get_attention_summary"}],
            "targets": ["FR-10508"],
        },
        "What do you mean by evidence conflict?": {"tools": [{"tool": "explain_conflict"}]},
        "go ahead and look at it": {"tools": [{"tool": "investigate_case"}]},
    }
    with session(DATABASE, extract=planner(plans)) as (Conversation, _engine):
        talking = Conversation()
        first = talking.say("what is wrong with FR-10508?")
        assert "get_attention_summary" in first["tools"] and first["focus_order"] == "FR-10508"
        follow = talking.say("What do you mean by evidence conflict?")
        assert "explain_conflict" in follow["tools"]
        assert [c["order"] for c in follow["cards"] if c["type"] == "conflict"] == ["FR-10508"]
        assert "Which order" not in (follow.get("text") or "")
        assert any("took FR-10508" in a["what"] for a in follow["activity"])
        # nothing is guessed when nothing was in focus, and an investigation is never started from focus
        fresh = Conversation().say("What do you mean by evidence conflict?")
        assert "Which order" in fresh["text"] and not fresh["cards"]
        again = Conversation()
        again.say("what is wrong with FR-10508?")
        asked = again.say("go ahead and look at it")
        assert not any(c.get("status") in ("running", "queued") for c in asked["cards"])
        assert "Investigate" in (
            asked.get("text") or ""
        )  # an offer: the person says Investigate or presses Start


@pytest.mark.skipif(not DATABASE, reason="needs the test database")
def test_an_ordinal_in_the_same_message_as_the_queue_means_that_turns_queue_and_a_bare_model_proposal_is_an_offer():
    from evals.copilot.session import session

    both = "show the queue and investigate the second one"
    vague = "could you do an audit on FR-10502 please"
    plans = {
        both: {"tools": [{"tool": "get_attention_summary"}, {"tool": "investigate_case"}]},
        vague: {"tools": [{"tool": "investigate_case"}], "targets": ["FR-10502"]},
    }
    with session(DATABASE, extract=planner(plans)) as (Conversation, _engine):
        reply = Conversation().say(both)
        queue = next(c for c in reply["cards"] if c["type"] == "attention")
        second = queue["cases"][1]["order"]
        investigation = [c for c in reply["cards"] if c["type"] == "investigation"]
        assert investigation and investigation[0]["order"] == second
        assert "investigate_case" in reply["tools"]
        # no start cue in the words: the validated order is offered with a Start button, nothing starts
        offer = Conversation().say(vague)
        assert not any(c.get("status") in ("running", "queued") for c in offer["cards"])
        assert (
            "investigate_case" not in offer["tools"]
        )  # shown its evidence instead; the person decides to start

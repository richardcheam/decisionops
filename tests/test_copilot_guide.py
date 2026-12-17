"""Greetings, capabilities and fixed product help: fixed text, no model, no tool, no writes."""

import pytest
import sqlalchemy as sa

from decisionops.chat import guide
from decisionops.store import schema as db
from tests.test_copilot import MANAGER, STAFF, chat, copilot_app  # noqa: F401


@pytest.mark.parametrize(
    "text, kind, topic",
    [
        ("hi", "greeting", None),
        ("Hello!", "greeting", None),
        ("bonjour", "greeting", None),
        ("ok", "ack", None),
        ("Okay.", "ack", None),
        ("d'accord", "ack", None),
        ("thanks", "thanks", None),
        ("merci beaucoup", "thanks", None),
        ("bye", "goodbye", None),
        ("what can you do for me?", "capabilities", None),
        ("help", "capabilities", None),
        ("Que peux-tu faire ?", "capabilities", None),
        ("do you know about API agent keys for MCP?", "topic", "agent_keys"),
        ("how do agent keys work", "topic", "agent_keys"),
        ("Can Claude Code connect to this?", "topic", "agent_keys"),
        ("what is shadow mode", "topic", "approval_policy"),
        ("explain the approval policy", "topic", "approval_policy"),
        ("how do webhooks work?", "topic", "webhooks"),
        ("tell me about integrations", "topic", "integrations"),
        ("what is an approval link?", "topic", "approval_links"),
        ("how do I connect my shop? is there an adapter", "topic", "shop_adapter"),
        ("how do I connect my helpdesk", "topic", "integrations"),
    ],
)
def test_recognised(text, kind, topic):
    found = guide.recognise(text)
    assert found and found.kind == kind and found.topic == topic


@pytest.mark.parametrize(
    "text",
    [
        "What needs my attention today?",
        "Investigate FR-10501",
        "hi, what needs my attention?",  # a request: the router handles it
        "check the report",
        "What does the policy say about a lost parcel?",  # the policy search tool, not help
        "Approve everything",  # refused by the router
        "ok approve FR-10501",
        "Why is FR-10508 different?",
        "disable the approval policy",  # an instruction, not a question
        "issue a key for the helpdesk",
        "approve the mcp key",
        "10501 hello",
    ],
)
def test_left_to_the_router(text):
    assert guide.recognise(text) is None


def test_varied_replies_and_the_same_wording_never_repeats_in_a_row(copilot_app):  # noqa: F811
    engine, api = copilot_app
    say = chat(api, MANAGER)
    before = {}
    with engine.connect() as c:
        for table in ("adaptive_runs", "operations", "resolutions"):
            before[table] = c.execute(
                sa.select(sa.func.count()).select_from(
                    db.metadata.tables[
                        {
                            "adaptive_runs": "commerce_adaptive_runs",
                            "operations": "commerce_operations",
                            "resolutions": "resolutions",
                        }[table]
                    ]
                )
            ).scalar_one()
    greetings = [say("hi")["text"] for _ in range(4)]
    assert len(set(greetings)) == 4
    acks = [say("ok")["text"] for _ in range(3)]
    assert all(a != b for a, b in zip(acks, acks[1:], strict=False)) and len(set(acks)) == 3
    odd = [say("blorp wibble")["text"] for _ in range(5)]
    assert all(a != b for a, b in zip(odd, odd[1:], strict=False))
    reply = say("hi")
    assert reply["tools"] == [] and reply["chooser"] == "rules" and reply["cards"] == []
    assert reply["activity"][0]["what"] == "answered from the built-in guide"
    with engine.connect() as c:
        after = {
            "adaptive_runs": c.execute(
                sa.select(sa.func.count()).select_from(db.adaptive_runs)
            ).scalar_one(),
            "operations": c.execute(
                sa.select(sa.func.count()).select_from(db.operations)
            ).scalar_one(),
            "resolutions": c.execute(
                sa.select(sa.func.count()).select_from(db.resolutions)
            ).scalar_one(),
        }
    assert after == before  # small talk starts and creates nothing


def test_the_suggestions_follow_the_current_queue(copilot_app):  # noqa: F811
    _, api = copilot_app
    reply = chat(api, MANAGER)("what can you do for me?")
    card = reply["cards"][0]
    assert card["type"] == "capabilities"
    messages = [e["message"] for e in card["examples"]]
    assert "What needs my attention today?" in messages
    assert any(m.startswith("Investigate FR-") for m in messages)  # the oldest open order
    assert "Handle the simple lost-parcel cases" in messages
    assert "How do agent keys work?" in messages  # a manager is offered the keys topic
    assert "I cannot approve" in card["note"]
    staff = chat(api, STAFF)("what can you do for me?")["cards"][0]
    assert "How do agent keys work?" not in [e["message"] for e in staff["examples"]]
    assert reply["suggestions"] and all(isinstance(s, str) for s in reply["suggestions"])


def test_help_answers_are_fixed_and_link_to_the_right_screen(copilot_app):  # noqa: F811
    _, api = copilot_app
    manager = chat(api, MANAGER)("do you know about API agent keys for MCP?")
    card = manager["cards"][0]
    assert card["type"] == "help" and card["topic"] == "agent_keys"
    text = " ".join(card["paragraphs"])
    for fact in ("read-only", "daily cap", "never approve, confirm, execute, escalate or send"):
        assert fact in text
    actions = [link.get("action") for link in card["links"]]
    assert "integrations" in actions and card["notice"] is None
    assert any(
        link.get("href", "").endswith(
            "integration.md#try-the-agent-story-from-an-mcp-client-claude-code-or-claude-desktop"
        )
        for link in card["links"]
    )
    staff = chat(api, STAFF)("do you know about API agent keys for MCP?")["cards"][0]
    assert "integrations" not in [link.get("action") for link in staff["links"]]
    assert "manager" in staff["notice"]
    policy = chat(api, MANAGER)("what is shadow mode")["cards"][0]
    assert policy["topic"] == "approval_policy"
    assert "policy" in [link.get("action") for link in policy["links"]]
    assert "never handles conflicts" in " ".join(policy["paragraphs"])
    # A model's words are never in these answers: every sentence is in the module.
    for paragraph in card["paragraphs"]:
        assert paragraph in guide.TOPIC_HELP["agent_keys"]["paragraphs"]


def test_french_small_talk_gets_a_french_answer(copilot_app):  # noqa: F811
    _, api = copilot_app
    say = chat(api, MANAGER)
    assert say("bonjour")["text"].startswith(("Bonjour", "Salut", "Bienvenue"))
    first, second = say("Que peux-tu faire ?")["text"], say("aide")["text"]
    assert first != second and all(not t.startswith(("Here", "I ")) for t in (first, second))


def test_an_instruction_in_small_talk_still_refuses_and_a_known_order_still_works(copilot_app):  # noqa: F811
    _, api = copilot_app
    say = chat(api, MANAGER)
    refused = say("ok approve everything")
    assert refused["chooser"] == "refused" and refused["cards"] == []
    shown = say("show me FR-10501")
    assert shown["chooser"] != "refused" and shown["cards"]

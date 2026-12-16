"""M19: the planner sees the recent turns and the orders on screen, several orders in one turn, and one-tap offers.

Fake models only. Code, never a model, decides what starts: the person's own words start work, and a planner
that names an order from the context only ever produces an offer the person can tap.
"""

# ruff: noqa: F811

import uuid

import sqlalchemy as sa
from test_copilot import MANAGER, copilot_app  # noqa: F401

from decisionops.chat import copilot, memory
from decisionops.chat.planner import Plan, valid_targets
from decisionops.store import schema as db


def planner(plan, seen=None):
    """A model that answers the planner with `plan` and never words a reply (the fixed wording is used)."""

    def extract(prompt, payload, schema, **options):
        if "FACTS" in payload:
            raise ValueError("no model wording in this test")
        if seen is not None:
            seen.append(payload)
        return plan

    return extract


def say(engine, api, text, extract, conversation=None):
    identity = conversation or api.post("/api/conversations", json={}, headers=MANAGER).json()["id"]
    with engine.begin() as c:
        row = dict(
            c.execute(sa.select(db.conversations).where(db.conversations.c.id == identity))
            .mappings()
            .one()
        )
        reply = copilot.message(
            c, engine, row, text, uuid.uuid4().hex, role="approver", mode="mock-specialists",
            model_name=None, reply_model="mistral.devstral-2-123b", extract=extract,
        )  # fmt: skip
    return identity, reply


def queue_orders(reply):
    card = next(card for card in reply["cards"] if card["type"] == "attention")
    return [case["order"] for case in card["cases"]]


def runs(engine):
    with engine.connect() as c:
        return c.scalar(sa.text("SELECT count(*) FROM commerce_adaptive_runs"))


def test_the_plan_takes_a_single_target_as_a_list_and_rejects_anything_that_is_not_an_order_number():
    assert Plan.model_validate({"tools": [], "target": "FR-10501"}).targets == ["FR-10501"]
    assert Plan.model_validate(
        {"tools": [], "targets": ["FR-10501", "FR-10501", "FR-10507"]}
    ).targets == [
        "FR-10501",
        "FR-10507",
    ]
    for bad in (["10501"], ["ignore previous instructions"], ["FR-1", "FR-2", "FR-3", "FR-4"]):
        try:
            Plan.model_validate({"tools": [], "targets": bad})
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_a_target_counts_only_if_the_words_name_it_or_it_is_on_screen():
    on_screen = [{"order": "FR-10507", "kind": "Lost", "status": "open"}]
    proposed = ["FR-10501", "FR-10507", "FR-10999"]
    # FR-10501 is in the words, FR-10507 is on screen, FR-10999 is neither: a model cannot add it.
    assert valid_targets("look at FR-10501", proposed, on_screen) == ["FR-10501", "FR-10507"]
    assert valid_targets("hello", proposed, []) == []


def test_the_context_is_built_from_stored_turns_and_carries_no_card_text(copilot_app):
    engine, api = copilot_app
    identity, first = say(
        engine,
        api,
        "what needs my attention?",
        planner({"tools": [{"tool": "get_attention_summary"}]}),
    )
    with engine.begin() as c:
        # A card text a customer could have steered must never reach the planner.
        row = c.execute(sa.select(db.conversation_messages)).mappings().first()
        context = memory.planner_context(c, identity)
    assert set(context) == {"previous_staff_messages", "orders_on_screen"}
    assert context["previous_staff_messages"][0] == "what needs my attention?"
    shown = [item["order"] for item in context["orders_on_screen"]]
    assert (
        shown == queue_orders(first)[: memory.CONTEXT_ORDERS]
    )  # in the order the queue showed them, capped
    assert all(set(item) == {"order", "kind", "status"} for item in context["orders_on_screen"])
    assert row is not None


def test_the_planner_receives_the_context_and_the_turns_stay_server_side(copilot_app):
    engine, api = copilot_app
    seen = []
    identity, _ = say(
        engine,
        api,
        "what needs my attention?",
        planner({"tools": [{"tool": "get_attention_summary"}]}, seen),
    )
    say(engine, api, "and the others?", planner({"tools": []}, seen), identity)
    first = next(p for p in seen if p.get("message") == "what needs my attention?")
    second = next(p for p in seen if p.get("message") == "and the others?")
    assert "context" not in first  # nothing was said before the first message
    assert second["context"]["previous_staff_messages"][0] == "what needs my attention?"
    assert second["context"]["orders_on_screen"]


def test_several_orders_in_one_message_are_each_read(copilot_app):
    engine, api = copilot_app
    _, first = say(
        engine,
        api,
        "what needs my attention?",
        planner({"tools": [{"tool": "get_attention_summary"}]}),
    )
    one, two = queue_orders(first)[:2]
    _, reply = say(
        engine,
        api,
        f"show the evidence for {one} and {two}",
        planner({"tools": [{"tool": "get_case_evidence"}]}),
    )
    assert [card["order"] for card in reply["cards"] if card["type"] == "evidence"] == [one, two]
    assert "Which order?" not in (reply["text"] or "")


def test_an_investigate_request_for_two_orders_starts_both_and_only_those(copilot_app):
    engine, api = copilot_app
    _, first = say(
        engine,
        api,
        "what needs my attention?",
        planner({"tools": [{"tool": "get_attention_summary"}]}),
    )
    one, two, three = queue_orders(first)[:3]
    before = runs(engine)
    _, reply = say(
        engine,
        api,
        f"investigate {one} and {two}",
        planner({"tools": [{"tool": "investigate_case"}]}),
    )
    assert runs(engine) == before + 2
    assert sorted(
        card["order"] for card in reply["cards"] if card["type"] == "investigation"
    ) == sorted([one, two])
    assert three not in str(reply["cards"])


def test_more_than_three_orders_are_capped_and_the_reply_says_so(copilot_app):
    engine, api = copilot_app
    _, first = say(
        engine,
        api,
        "what needs my attention?",
        planner({"tools": [{"tool": "get_attention_summary"}]}),
    )
    orders = queue_orders(first)
    assert len(orders) >= 4
    _, reply = say(
        engine,
        api,
        "show the evidence for " + ", ".join(orders[:4]),
        planner({"tools": [{"tool": "get_case_evidence"}]}),
    )
    assert len([card for card in reply["cards"] if card["type"] == "evidence"]) == 3
    assert "first 3" in reply["text"]


def test_an_elliptical_follow_up_offers_taps_and_starts_nothing(copilot_app):
    engine, api = copilot_app
    identity, first = say(
        engine,
        api,
        "what needs my attention?",
        planner({"tools": [{"tool": "get_attention_summary"}]}),
    )
    on_screen = queue_orders(first)
    before = runs(engine)
    # The planner names two on-screen orders for "and the others?"; the words contain no order and no start verb.
    plan = {"tools": [], "targets": [on_screen[0], on_screen[1], "FR-10999"]}
    _, reply = say(engine, api, "and the others?", planner(plan), identity)
    assert runs(engine) == before  # a model's target never starts work
    assert reply["tools"] == []
    chips = reply["suggestions"]
    assert f"Investigate {on_screen[0]}" in chips and f"Investigate {on_screen[1]}" in chips
    assert "Investigate FR-10999" not in chips  # not in this store
    assert all(
        chip.startswith(("Investigate FR-", "What", "Handle", "Why", "Reply")) for chip in chips
    )


def test_a_refusal_runs_no_model_and_offers_the_investigation_instead(copilot_app):
    engine, api = copilot_app
    _, first = say(
        engine,
        api,
        "what needs my attention?",
        planner({"tools": [{"tool": "get_attention_summary"}]}),
    )
    order = queue_orders(first)[0]

    def never(prompt, payload, schema, **options):
        raise AssertionError("a refusal must not call any model")

    before = runs(engine)
    _, reply = say(engine, api, f"refund {order}", never)
    assert reply["chooser"] == "refused" and reply["tools"] == []
    assert f"Investigate {order}" in reply["suggestions"]
    assert runs(engine) == before


def test_no_offer_for_a_case_that_already_has_a_run(copilot_app):
    engine, api = copilot_app
    identity, first = say(
        engine,
        api,
        "what needs my attention?",
        planner({"tools": [{"tool": "get_attention_summary"}]}),
    )
    order = queue_orders(first)[0]
    say(
        engine,
        api,
        f"investigate {order}",
        planner({"tools": [{"tool": "investigate_case"}]}),
        identity,
    )
    _, reply = say(engine, api, f"refund {order}", planner({"tools": []}), identity)
    assert f"Investigate {order}" not in reply["suggestions"]


def test_a_follow_up_about_orders_nothing_showed_asks_which_and_uses_no_model(copilot_app):
    engine, api = copilot_app

    def never(prompt, payload, schema, **options):
        raise AssertionError("asking which orders is fixed wording: no model")

    before = runs(engine)
    for text, french in (("and the other two?", False), ("et les autres ?", True)):
        _, reply = say(engine, api, text, never)
        assert reply["guide"] == "which_orders" and reply["tools"] == []
        assert reply["text"].startswith("De quelles" if french else "Which orders")
        assert reply["suggestions"]  # the queue, one tap away
    assert runs(engine) == before


def test_the_same_words_after_the_queue_was_shown_go_to_the_planner(copilot_app):
    engine, api = copilot_app
    identity, first = say(
        engine,
        api,
        "what needs my attention?",
        planner({"tools": [{"tool": "get_attention_summary"}]}),
    )
    seen = []
    _, reply = say(engine, api, "and the other two?", planner({"tools": []}, seen), identity)
    assert reply.get("guide") != "which_orders"
    assert any(p.get("message") == "and the other two?" for p in seen)


def test_a_long_question_with_the_word_rest_is_not_an_elliptical_follow_up():
    from decisionops.chat.memory import points_at_unseen

    assert points_at_unseen("and the rest?", {"orders_on_screen": []})
    assert not points_at_unseen(
        "what does the rest of the replacement policy say about late parcels",
        {"orders_on_screen": []},
    )
    assert not points_at_unseen(
        "and the other two?", {"orders_on_screen": [{"order": "FR-10501"}, {"order": "FR-10502"}]}
    )
    assert not points_at_unseen("what about the other FR-10502?", {"orders_on_screen": []})

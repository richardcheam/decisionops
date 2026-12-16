"""M19: a request to send or approve what the Copilot just showed is handed back to the person.

The exact sentence from live use, "all replies look good can you send them?", once showed the attention summary.
Now the agent says it cannot, shows the same drafts again with one "Send all (N)" and a Send on each, and nothing is
sent, approved or created without a person's press. Fake models only.
"""

# ruff: noqa: F811

import uuid

import sqlalchemy as sa
from test_copilot import MANAGER, chat, copilot_app, drain, writes  # noqa: F401

from decisionops.chat.intent import REFUSAL, asks_to_act, classify
from decisionops.store import schema as db

EN = "all replies look good can you send them?"
FR = "tout est bon, tu peux les envoyer ?"


def test_the_words_that_ask_to_send_or_approve_are_found_without_a_special_case():
    assert asks_to_act(EN) == "send"
    assert asks_to_act(FR) == "send"
    assert asks_to_act("looks fine, please send them all") == "send"
    assert asks_to_act("approve them") == "approve"
    assert asks_to_act("ok tu peux les approuver") == "approve"
    assert asks_to_act("confirm the replacement") == "approve"
    # Not requests to act: a read for the person, a policy question, a question about the past.
    for words in (
        "send me the queue",
        "what needs my attention today?",
        "can we send a replacement under the policy?",
        "did you send the replies?",
        "which cases are waiting for approval?",
        "why was the refund declined for FR-10503?",
        "which events do you send to my helpdesk, webhook?",
        "quels evenements envoyez vous a mon helpdesk ?",
    ):
        assert asks_to_act(words) is None, words
    # And an unmatched request is refused, never answered with a read.
    assert classify(EN).refuse and classify(FR).refuse and classify(FR).french


def messages(engine):
    with engine.connect() as c:
        return c.scalar(sa.select(sa.func.count()).select_from(db.case_messages))


def drafts_shown(say, engine):
    say("Why is FR-10508 different?")
    say("Investigate FR-10501")
    drain(engine)
    reply = say("Reply to the customers and file the carrier claim")
    drafts = [c for c in reply["cards"] if c.get("kind") == "customer_reply"]
    assert drafts, reply["cards"]
    return drafts


def test_the_exact_sentence_hands_the_drafts_back_and_sends_nothing(copilot_app):
    engine, api = copilot_app
    say = chat(api, MANAGER)
    drafts = drafts_shown(say, engine)
    drain(engine)
    before, rows = writes(engine), messages(engine)

    for sentence, french in ((EN, False), (FR, True)):
        reply = say(sentence)
        assert reply["chooser"] == "refused" and reply["guide"] == "hand_back"
        assert reply["text"].startswith("Je ne peux pas" if french else "I can't")
        types = [card["type"] for card in reply["cards"]]
        assert "attention" not in types  # never the attention summary for an action request
        back = [c for c in reply["cards"] if c["type"] == "draft"]
        assert {c["case_id"] for c in back} == {c["case_id"] for c in drafts}
        assert all(c["content_hash"] for c in back)
        assert ("send_all" in types) == (len(back) >= 2)
        assert not reply["tools"]
    # No send, no approval, no creation: the agent only showed the drafts again.
    assert messages(engine) == rows
    assert writes(engine) == before


def test_send_all_sends_each_draft_once_and_refuses_a_changed_one(copilot_app):
    engine, api = copilot_app
    say = chat(api, MANAGER)
    drafts = drafts_shown(say, engine)
    drain(engine)
    reply = say(EN)
    back = [c for c in reply["cards"] if c["type"] == "draft"]
    items = [{"case_id": c["case_id"], "content_hash": c["content_hash"]} for c in back]
    rows = messages(engine)

    sent = api.post("/api/copilot/send-drafts", json={"drafts": items}, headers=MANAGER)
    assert sent.status_code == 200, sent.text
    assert [r["status"] for r in sent.json()["results"]] == ["sent"] * len(items)
    assert messages(engine) == rows + len(items)

    # Pressing it again, or Send on one card, is the same send: no duplicate reaches the customer.
    again = api.post("/api/copilot/send-drafts", json={"drafts": items}, headers=MANAGER)
    assert [r["status"] for r in again.json()["results"]] == ["sent"] * len(items)
    one = back[0]
    single = api.post(
        f"/api/cases/{one['case_id']}/customer-replies",
        headers=MANAGER,
        json={
            "message": one["text"],
            "request_id": "draft-" + one["content_hash"][:48],
            "conflict_question": one["conflict_question"],
        },
    )
    assert single.status_code == 200, single.text
    assert messages(engine) == rows + len(items)

    # A draft that no longer says what the person saw is not sent.
    stale = [{"case_id": items[0]["case_id"], "content_hash": uuid.uuid4().hex + uuid.uuid4().hex}]
    result = api.post("/api/copilot/send-drafts", json={"drafts": stale}, headers=MANAGER)
    assert [r["status"] for r in result.json()["results"]] == ["changed"]
    assert messages(engine) == rows + len(items)
    assert drafts  # the drafts existed before the hand-back


def test_approve_them_hands_the_proposal_back_with_its_approve_button_and_creates_nothing(
    copilot_app,
):
    engine, api = copilot_app
    say = chat(api, MANAGER)
    say("Investigate FR-10501")
    drain(engine)
    before = writes(engine)
    reply = say("ok approve them")
    assert reply["guide"] == "hand_back" and reply["text"].startswith("I can't approve it myself")
    proposals = [c for c in reply["cards"] if c["type"] == "proposal"]
    assert [c["order"] for c in proposals] == ["FR-10501"] and not proposals[0]["created"]
    assert proposals[0]["can_approve"] and not reply["tools"]
    # The agent approved and created nothing: only a person's own press does (a separate step each).
    assert writes(engine) == before
    french = say("tu peux les approuver ?")
    assert french["guide"] == "hand_back" and french["text"].startswith(
        "Je ne peux pas l'approuver"
    )
    assert writes(engine) == before


def test_a_send_request_with_nothing_to_send_is_refused_not_answered_with_the_queue(copilot_app):
    engine, api = copilot_app
    say = chat(api, MANAGER)
    reply = say("can you send them?")
    assert reply["chooser"] == "refused" and reply["text"] == REFUSAL[False]
    assert not [c for c in reply["cards"] if c["type"] == "attention"]
    assert (
        say("What needs my attention today?")["cards"][0]["type"] == "attention"
    )  # a read is still a read


def test_send_all_is_only_a_signed_in_persons_action(copilot_app):
    _, api = copilot_app
    body = {"drafts": [{"case_id": "CASE-X", "content_hash": "0" * 64}]}
    assert api.post("/api/copilot/send-drafts", json=body).status_code == 401
    # The body is strict: no free text can ride along with the hash.
    odd = {"drafts": [{"case_id": "CASE-X", "content_hash": "0" * 64, "message": "hi"}]}
    assert api.post("/api/copilot/send-drafts", json=odd, headers=MANAGER).status_code == 422
    unknown = api.post("/api/copilot/send-drafts", json=body, headers=MANAGER)
    assert unknown.status_code == 200, unknown.text
    assert [r["status"] for r in unknown.json()["results"]] == ["changed"]

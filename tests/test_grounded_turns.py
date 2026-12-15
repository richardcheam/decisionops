"""Grounded replies inside real Copilot turns: verified wording is used, anything invented falls back."""

# ruff: noqa: F811

import uuid

from test_copilot import MANAGER, chat, copilot_app, drain  # noqa: F401


class FakeModel:
    """Answers the router with no tools and composes a reply with the given function."""

    def __init__(self, compose):
        self.compose, self.composed = compose, []

    def __call__(self, prompt, payload, schema, **options):
        if "FACTS" in payload:
            self.composed.append(payload)
            reply = self.compose(payload["FACTS"])
            if isinstance(reply, Exception):
                raise reply
            return {"reply": reply}
        return {"tools": [], "target": None}


def turn(engine, api, text, extract, conversation=None):
    from decisionops.chat import copilot
    from decisionops.store import schema as db
    import sqlalchemy as sa

    identity = conversation or api.post("/api/conversations", json={}, headers=MANAGER).json()["id"]
    with engine.begin() as c:
        row = (
            c.execute(sa.select(db.conversations).where(db.conversations.c.id == identity))
            .mappings()
            .one()
        )
        reply = copilot.message(
            c,
            engine,
            dict(row),
            text,
            uuid.uuid4().hex,
            role="approver",
            mode="mock-specialists",
            model_name="eu.amazon.nova-micro-v1:0",
            extract=extract,
        )
    return identity, reply


def queue_reply(facts):
    queue = facts["facts"]["queue"]
    return f"{queue['open_cases']} cases are open and {queue['waiting_for_a_person']} wait for a person."


def test_the_queue_answer_uses_the_stores_numbers_and_says_which_wait_for_a_person(copilot_app):  # noqa: F811
    engine, api = copilot_app
    model = FakeModel(queue_reply)
    _, reply = turn(engine, api, "is there anything else?", model)
    queue = model.composed[0]["FACTS"]["facts"]["queue"]
    assert (
        reply["text"]
        == f"{queue['open_cases']} cases are open and {queue['waiting_for_a_person']} wait for a person."
    )
    assert reply["grounding"] == {"used": "model", "reason": "verified"}
    assert reply["suggestions"]  # the clickable examples are kept
    assert any(step["who"] == "Reply check" for step in reply["activity"])


def test_an_invented_number_falls_back_to_the_standard_wording_and_the_turn_still_works(
    copilot_app,
):  # noqa: F811
    engine, api = copilot_app
    model = FakeModel(lambda facts: "There are 99 cases open.")
    _, reply = turn(engine, api, "is there anything else?", model)
    assert reply["grounding"]["used"] == "template" and reply["grounding"]["reason"] == "rejected"
    assert "99" not in (reply["text"] or "")
    assert reply["text"]  # the fixed fallback wording
    assert reply["suggestions"]


def test_a_failing_model_never_breaks_the_turn(copilot_app):  # noqa: F811
    engine, api = copilot_app
    model = FakeModel(lambda facts: RuntimeError("timeout"))
    _, reply = turn(engine, api, "is there anything else?", model)
    assert reply["grounding"]["used"] == "template" and reply["text"]


def test_a_question_about_one_case_is_answered_from_its_records(copilot_app):  # noqa: F811
    engine, api = copilot_app
    say = chat(api, MANAGER)
    case_id = say("Investigate FR-10504")["cards"][0]["case_id"]
    drain(engine)

    def compose(facts):
        case = facts["facts"]["cases"][0]
        return (
            f"{case['order']}: {case['conditions_met']} of {case['conditions_total']} conditions are met "
            f"and the proposal is {case['proposal']['status']}."
        )

    model = FakeModel(compose)
    from decisionops.chat import copilot
    import sqlalchemy as sa
    from decisionops.store import schema as db

    identity = api.post("/api/conversations", json={}, headers=MANAGER).json()["id"]
    with engine.begin() as c:
        row = dict(
            c.execute(sa.select(db.conversations).where(db.conversations.c.id == identity))
            .mappings()
            .one()
        )
    with engine.begin() as c:
        reply = copilot.message(
            c,
            engine,
            row,
            "what is the issue with FR-10504?",
            uuid.uuid4().hex,
            role="approver",
            mode="mock-specialists",
            model_name="m",
            extract=_route_to_evidence(model),
        )
    assert reply["grounding"] == {"used": "model", "reason": "verified"}, reply["grounding"]
    assert "8 of 8 conditions are met" in reply["text"] and "awaiting review" in reply["text"]
    assert case_id in reply["case_ids"]


def _route_to_evidence(model):
    def extract(prompt, payload, schema, **options):
        if "FACTS" in payload:
            return model(prompt, payload, schema, **options)
        return {"tools": [{"tool": "get_case_evidence"}], "target": "FR-10504"}

    return extract


def test_a_refused_request_never_reaches_the_composer(copilot_app):  # noqa: F811
    engine, api = copilot_app
    model = FakeModel(lambda facts: "Approved everything.")
    _, reply = turn(engine, api, "approve everything", model)
    assert model.composed == [] and "grounding" not in reply
    assert "Approved" not in (reply["text"] or "")


def test_without_a_model_nothing_changes(copilot_app):  # noqa: F811
    engine, api = copilot_app
    _, reply = turn(engine, api, "is there anything else?", None)
    assert "grounding" not in reply and reply["text"]

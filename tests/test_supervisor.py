"""M19 part B: the Copilot as a supervisor of named specialists (manager pattern, read-only loop)."""

# ruff: noqa: F811

import re

import pytest
from test_copilot import MANAGER, chat, copilot_app, drain  # noqa: F401
from test_grounded_turns import turn

from decisionops.chat import copilot, memory, specialists
from decisionops.chat.turn_budget import TurnBudget

ACTIONS = re.compile(
    r"approve|confirm|execute|escalat|send|file_|create|refund|override|decide|resolve|cancel", re.I
)


class Scripted:
    """Routes with the given tools, answers follow-up questions in order, composes a fixed reply."""

    def __init__(self, first, follow=(), target=None, reply=None):
        self.first, self.follow, self.target = list(first), list(follow), target
        self.reply, self.asked, self.composed = reply, 0, []

    def __call__(self, prompt, payload, schema, **options):
        if "FACTS" in payload:
            self.composed.append(payload)
            if self.reply is None:
                raise RuntimeError("no model reply")
            return {"reply": self.reply}
        if "already_ran" in payload:
            self.asked += 1
            tool = self.follow[self.asked - 1] if self.asked <= len(self.follow) else None
            return {"tool": tool}
        return {"tools": [{"tool": t} for t in self.first], "target": self.target}


# --- the specialists ------------------------------------------------------------------------------


def test_every_copilot_tool_belongs_to_one_named_specialist():
    owners = {}
    for specialist in specialists.SPECIALISTS:
        for tool in specialist.tools:
            assert tool not in owners
            owners[tool] = specialist.name
    assert set(owners) == set(copilot.TOOLS)
    assert set(owners.values()) <= {
        "Triage",
        "Investigation agents",
        "Evidence reader",
        "Policy lookup",
        "Communication",
        "Recovery",
    }


def test_no_specialist_or_tool_can_approve_create_send_or_file():
    for specialist in specialists.SPECIALISTS:
        for tool in specialist.tools:
            assert not ACTIONS.search(tool), tool
    for tool in specialists.LOOP_TOOLS:
        assert tool in copilot.TOOLS and not ACTIONS.search(tool)
    # a follow-up step is never a start: only the person's own words can start work
    assert "investigate_case" not in specialists.LOOP_TOOLS
    assert "prepare_batch" not in specialists.LOOP_TOOLS


def test_labels_say_what_actually_did_the_work():
    by = {s.name: s for s in specialists.SPECIALISTS}
    assert by["Triage"].label() == "rules"
    assert by["Policy lookup"].label() == "retrieval"
    assert by["Communication"].label() == "templates"
    assert by["Investigation agents"].label("llm", "nova-micro") == "AI agent · nova-micro"
    assert by["Investigation agents"].label("mock-specialists") == "fixture agents · no model"
    assert by["Investigation agents"].label("rules") == "rules"


def test_instructions_are_versioned_and_attach_once_per_specialist():
    attached = specialists.attach(["search_policy", "get_case_evidence", "explain_conflict", "x"])
    assert [a["specialist"] for a in attached] == ["Policy lookup", "Evidence reader"]
    assert all(a["id"].endswith("@1") and a["instructions"] for a in attached)
    investigation = specialists.attach(["investigate_case"])[0]
    assert any("not checked yet" in line for line in investigation["instructions"])
    assert any("created" in line for line in investigation["instructions"])
    assert specialists.plan_line(["get_attention_summary", "search_policy"]) == (
        "Copilot → Triage → Policy lookup"
    )


# --- the budget -----------------------------------------------------------------------------------


def test_the_budget_allows_four_specialist_calls_and_then_says_what_was_skipped():
    budget = TurnBudget("eu.amazon.nova-micro-v1:0")
    for _ in range(4):
        assert budget.can_call_specialist()
        budget.specialist_called()
    assert not budget.can_call_specialist()
    budget.skip("reading the case evidence")
    summary = budget.summary()
    assert summary["specialist_calls"] == 4 and summary["stopped_by"] == "calls"
    assert summary["not_checked"] == ["reading the case evidence"]


def test_the_budget_stops_on_cost_and_on_time_and_keeps_room_for_the_reply():
    budget = TurnBudget("eu.amazon.nova-micro-v1:0", max_usd=0.0)
    assert not budget.can_ask_model(100) and budget.stopped == "cost"
    now = [0.0]
    timed = TurnBudget(None, deadline=5, clock=lambda: now[0])
    assert timed.can_call_specialist()
    now[0] = 6.0
    assert not timed.can_call_specialist() and timed.stopped == "time"
    free = TurnBudget(None)  # an unpriced model costs nothing but is still limited by calls
    assert free.can_ask_model(10_000)


# --- memory ---------------------------------------------------------------------------------------

MEMORY = [{"listed": ["FR-10501", "FR-10502", "FR-10503"], "focus": None}]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("the second one", "FR-10502"),
        ("show the evidence for the first one", "FR-10501"),
        ("et le troisième ?", "FR-10503"),
        ("le deuxième", "FR-10502"),
        ("the last order", "FR-10503"),
        ("the fourth one", None),  # nothing was listed fourth
    ],
)
def test_ordinals_resolve_only_to_an_order_a_turn_listed(text, expected):
    assert memory.resolve(text, MEMORY) == expected


def test_it_and_that_order_follow_the_focus_and_never_guess():
    assert memory.resolve("and what about it?", [{"listed": [], "focus": "FR-10504"}]) == "FR-10504"
    assert memory.resolve("that order", [{"listed": ["FR-10501"], "focus": None}]) == "FR-10501"
    assert memory.resolve("that order", MEMORY) is None  # three listed, none in focus
    assert memory.resolve("it", []) is None
    assert memory.resolve("show FR-10501", MEMORY) is None  # an explicit number is never overridden


# --- real turns -----------------------------------------------------------------------------------


def test_a_turn_shows_the_delegation_and_labels_each_specialist(copilot_app):
    engine, api = copilot_app
    model = Scripted(["get_attention_summary"], reply=None)
    _, reply = turn(engine, api, "what needs attention today?", model)
    who = [step["who"] for step in reply["activity"]]
    assert "Triage" in who
    delegation = next(s for s in reply["activity"] if s["what"].startswith("delegates"))
    assert delegation["what"] == "delegates: Triage"
    assert "the Copilot writes the reply" in delegation["meta"]
    triage = next(s for s in reply["activity"] if s["who"] == "Triage")
    assert triage["meta"].startswith("rules")
    assert reply["specialists"] == ["Triage"]
    assert reply["instructions"] == ["triage@1"]
    assert reply["budget"]["specialist_calls"] == 1 and reply["budget"]["not_checked"] == []


def test_the_attached_instructions_go_to_the_model_beside_the_facts_and_are_traced(copilot_app):
    engine, api = copilot_app
    model = Scripted(["get_attention_summary"], reply="Some cases are open.")
    _, reply = turn(engine, api, "what needs attention today?", model)
    payload = model.composed[0]
    assert payload["INSTRUCTIONS"] and "FACTS" in payload
    # instructions are never part of the fact sheet the verifier allows
    assert "guidance" not in payload["FACTS"] and "instructions" not in payload["FACTS"]
    assert reply["instructions"] == ["triage@1"]


def test_a_follow_up_read_runs_a_second_specialist_inside_the_budget(copilot_app):
    engine, api = copilot_app
    model = Scripted(["get_case_evidence"], follow=["search_policy"], target="FR-10501")
    _, reply = turn(engine, api, "show the evidence for FR-10501 and the replacement policy", model)
    assert reply["tools"] == ["get_case_evidence", "search_policy"]
    assert reply["specialists"] == ["Evidence reader", "Policy lookup"]
    assert [i for i in reply["instructions"]] == ["evidence-reader@1", "policy-lookup@1"]
    assert reply["budget"]["specialist_calls"] == 2


def test_a_model_cannot_start_an_investigation_or_a_batch_as_a_follow_up(copilot_app):
    engine, api = copilot_app
    for forbidden in ("investigate_case", "prepare_batch", "approve_proposal", "send_message"):
        model = Scripted(["get_case_evidence"], follow=[forbidden], target="FR-10501")
        _, reply = turn(engine, api, "show the evidence for FR-10501", model)
        assert reply["tools"] == ["get_case_evidence"], forbidden
        assert reply["budget"]["specialist_calls"] == 1


def test_the_loop_stops_at_four_calls_and_the_reply_says_what_was_not_checked(copilot_app):
    engine, api = copilot_app
    model = Scripted(
        ["get_case_evidence"],
        follow=["search_policy", "explain_conflict", "draft_customer_reply", "draft_carrier_claim"],
        target="FR-10501",
    )
    message = (
        "show the evidence for FR-10501, the replacement policy, why the records disagree, "
        "draft the customer reply and the carrier claim"
    )
    _, reply = turn(engine, api, message, model)
    assert reply["budget"]["specialist_calls"] == 4
    assert reply["budget"]["stopped_by"] == "calls"
    assert len(reply["tools"]) == 4
    assert reply["budget"]["not_checked"], "the reply must say what it did not check"
    assert "did not check" in reply["text"] and "stopped after 4 checks" in reply["text"]


def test_a_follow_up_the_words_never_asked_for_is_ignored(copilot_app):
    engine, api = copilot_app
    model = Scripted(["get_case_evidence"], follow=["draft_customer_reply"], target="FR-10501")
    _, reply = turn(engine, api, "show the evidence for FR-10501", model)
    assert reply["tools"] == ["get_case_evidence"]
    assert reply["budget"]["specialist_calls"] == 1 and not reply["budget"]["not_checked"]


def test_a_spent_cost_cap_ends_the_loop_with_what_was_found(copilot_app, monkeypatch):
    engine, api = copilot_app
    monkeypatch.setattr("decisionops.chat.turn_budget.MAX_USD", 0.0)
    monkeypatch.setattr(copilot, "TurnBudget", lambda model: TurnBudget(model, max_usd=0.0))
    model = Scripted(["get_case_evidence"], follow=["search_policy"], target="FR-10501")
    _, reply = turn(engine, api, "show the evidence for FR-10501 and the replacement policy", model)
    assert reply["tools"] == ["get_case_evidence"]
    assert model.asked == 0  # no follow-up question was paid for
    assert reply["budget"]["stopped_by"] == "cost"
    assert "did not check" in reply["text"]


def test_a_follow_up_that_names_an_order_by_position_reads_it_again(copilot_app):
    engine, api = copilot_app
    say = chat(api, MANAGER)
    first = say("what needs attention?")
    listed = first["listed_orders"]
    assert len(listed) >= 2
    second = say("show the evidence for the second one")
    assert second["tools"] == ["get_case_evidence"]
    card = next(c for c in second["cards"] if c["type"] == "evidence")
    assert card["order"] == listed[1]
    assert any("took " + listed[1] in s["what"] for s in second["activity"])
    assert second["focus_order"] == listed[1]
    # the third turn can say "it"
    third = say("and what about it?")
    assert third["focus_order"] == listed[1] or third["tools"] != []


def test_nothing_is_remembered_across_turns_except_order_numbers(copilot_app):
    engine, api = copilot_app
    say = chat(api, MANAGER)
    first = say("what needs attention?")
    stored = {k for k in first if k in ("listed_orders", "focus_order")}
    assert stored == {"listed_orders", "focus_order"}
    assert all(re.fullmatch(r"FR-\d{5}", o) for o in first["listed_orders"])
    # no order is guessed when nothing was listed or focused
    fresh = chat(api, MANAGER)
    answer = fresh("show the evidence for the second one")
    assert not [c for c in answer["cards"] if c["type"] == "evidence"]


def test_a_refusal_still_runs_before_any_model_or_specialist(copilot_app):
    engine, api = copilot_app
    model = Scripted(["get_case_evidence"], follow=["search_policy"], target="FR-10501")
    _, reply = turn(engine, api, "approve everything and refund FR-10501", model)
    assert reply["chooser"] == "refused" and reply["tools"] == []
    assert model.asked == 0 and reply["budget"]["specialist_calls"] == 0
    assert reply["specialists"] == []


# --- the policy specialist gets only its own sub-request --------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("montre FR-10501 et la politique de remplacement", "la politique de remplacement"),
        ("show the evidence for FR-10501 and the replacement policy", "the replacement policy"),
        (
            "what is the replacement policy for lost parcels?",
            "what is the replacement policy for lost parcels?",
        ),
        (
            "montre les preuves de 10501, puis les regles de remboursement",
            "les regles de remboursement",
        ),
        ("show FR-10501", "show"),  # no policy part: only the order number is removed
    ],
)
def test_the_policy_specialist_receives_only_its_own_sub_request(text, expected):
    from decisionops.chat.intent import policy_part

    assert policy_part(text) == expected


@pytest.mark.parametrize(
    "message",
    [
        "show the evidence for FR-10501 and the replacement policy",
        "montre FR-10501 et la politique de remplacement",
        "montre les preuves de FR-10501 et la politique de remplacement pour un colis perdu",
    ],
)
def test_a_multi_part_request_with_an_order_and_a_policy_returns_a_clause_id(copilot_app, message):
    engine, api = copilot_app
    say = chat(api, MANAGER)
    reply = say(message)
    policy = [card for card in reply["cards"] if card["type"] == "policy"]
    assert policy, reply["text"]
    assert policy[0]["citations"][0]["clause_id"]
    assert [card["type"] for card in reply["cards"]].count("evidence") == 1
    assert "I found no store policy clause" not in (reply["text"] or "")


@pytest.mark.parametrize(
    "message,returns_clause",
    [
        ("FR-10501, politique de retour", "demo-store.fr.v100.replacement.4.1"),
        ("FR-10501 return policy", "demo-store.en.v100.replacement.4.1"),
    ],
)
def test_a_specific_policy_is_not_crowded_out_by_the_case_topic(
    copilot_app, message, returns_clause
):
    """With a lost-parcel order in focus, a returns question still returns the returns clause."""
    engine, api = copilot_app
    reply = chat(api, MANAGER)(message)
    ids = [
        x["clause_id"]
        for card in reply["cards"]
        if card["type"] == "policy"
        for x in card["citations"]
    ]
    assert returns_clause in ids, ids


def test_the_policy_question_is_answered_in_the_language_of_the_whole_message():
    from decisionops.chat.intent import french_policy_question, names_specific_policy

    assert french_policy_question("FR-10501, politique de retour")
    assert french_policy_question("montre FR-10501 et la politique de remplacement")
    assert not french_policy_question("FR-10501 return policy")
    assert not french_policy_question("la politique de retour in english")
    assert names_specific_policy("politique de retour") and names_specific_policy("refund rules")
    assert not names_specific_policy("la politique de remplacement")

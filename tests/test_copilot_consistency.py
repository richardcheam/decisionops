"""A created replacement never sits next to evidence that says "not checked yet" (the FR-10504 report)."""

from test_copilot import MANAGER, chat, copilot_app, drain  # noqa: F401


def cards(api, case_id):
    view = api.get(f"/api/copilot/cases/{case_id}", headers=MANAGER).json()
    return {card["type"]: card for card in view["cards"]}, view


def create_replacement(engine, api, say):
    from decisionops.agents.execution_worker import work_once as execute_once

    case_id = say("Investigate FR-10504")["cards"][0]["case_id"]
    drain(engine)
    proposal = cards(api, case_id)[0]["proposal"]
    approved = api.post(
        f"/api/cases/{case_id}/review",
        headers=MANAGER,
        json={k: proposal[k] for k in ("generation", "proposal_id", "content_hash")}
        | {"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    operation = cards(api, case_id)[0]["proposal"]["operation_id"]
    api.post(f"/api/cases/{case_id}/execute", headers=MANAGER, json={"operation_id": operation})
    for _ in range(6):
        execute_once(engine)
    return case_id


def test_a_created_replacement_keeps_the_evidence_it_was_created_on(copilot_app):  # noqa: F811
    engine, api = copilot_app
    say = chat(api, MANAGER)
    case_id = create_replacement(engine, api, say)
    by_type, view = cards(api, case_id)
    assert by_type["proposal"]["created"] is True
    evidence = by_type["evidence"]
    # All eight conditions as checked before creation, none "not checked yet".
    assert evidence["recorded_at_creation"] is True
    assert evidence["evidence_current"] is True
    assert evidence["carrier_checked"] and evidence["stock_checked"]
    assert len(evidence["facts"]) == 8 and all(f["value"] is True for f in evidence["facts"])
    # The live stock count already includes this replacement, so it is not shown as evidence.
    assert all(item["available"] is None for item in evidence["items"])
    join = [s for s in view["activity"]["steps"] if s["who"] == "Join"]
    assert join[0]["what"] == "8 of 8 conditions met"
    # Asking again changes nothing about what is shown.
    say("what is the issue with FR-10504 order?")
    again, view = cards(api, case_id)
    assert again["evidence"]["facts"] == evidence["facts"]
    assert [s for s in view["activity"]["steps"] if s["who"] == "Join"] == join


def test_an_open_proposal_is_not_marked_recorded(copilot_app):  # noqa: F811
    engine, api = copilot_app
    say = chat(api, MANAGER)
    case_id = say("Investigate FR-10504")["cards"][0]["case_id"]
    drain(engine)
    evidence = cards(api, case_id)[0]["evidence"]
    assert evidence["recorded_at_creation"] is False
    assert evidence["items"][0]["available"] is not None


def test_the_activity_panel_says_what_the_turn_was_not_that_no_tool_was_chosen(copilot_app):  # noqa: F811
    _, api = copilot_app
    say = chat(api, MANAGER)
    for text in ("Investigate FR-10504", "show me the weather forecast"):
        first = say(text)["activity"][0]["what"]
        assert first.startswith("Your request:"), first
        assert "no tool" not in first

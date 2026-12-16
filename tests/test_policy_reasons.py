"""Plain reasons for manual review, the model-read guard and the hourly rate brake (M19 policy check)."""

# ruff: noqa: F811

from datetime import timedelta
import re

import pytest

from decisionops.domain import brakes, policy_reasons
from decisionops.domain.approval_policy import evaluate
from decisionops.domain.eligibility import REQUIREMENTS

from test_approval_brakes import AT, ORDERS, STORE, proposals, shop, step, turn_on, versions  # noqa: F401
from test_copilot import MANAGER, chat, copilot_app, drain  # noqa: F401

POLICY = {"mode": "on", "actions": ["replace", "refund"], "limit_minor": 3000}
GOOD = {
    "claim_type": "not_received",
    "action": "replace",
    "facts": dict.fromkeys(REQUIREMENTS, True),
    "amount_minor": 2900,
    "currency": "EUR",
    "conflict": False,
    "model_only": False,
}


def reasons_the_policy_can_give():
    outcomes = [
        evaluate({**POLICY, "mode": "off"}, **GOOD),
        evaluate(POLICY, **GOOD, unavailable=["compensations"]),
        evaluate(POLICY, **{**GOOD, "conflict": True}),
        evaluate(POLICY, **{**GOOD, "model_only": True}),
        evaluate(POLICY, **{**GOOD, "action": "voucher"}),
        evaluate(POLICY, **{**GOOD, "amount_minor": 99999}),
        evaluate(POLICY, **{**GOOD, "facts": {}}),
        evaluate(POLICY, **GOOD),
    ]
    return {outcome["reason"] for outcome in outcomes}


def test_every_policy_reason_and_every_brake_has_a_plain_sentence():
    codes = reasons_the_policy_can_give() | {
        "proposal_or_evidence_changed",
        "no_reviewable_proposal",
    }
    codes |= {"brake_" + reason for reason in brakes.REASONS}
    assert len(codes) >= 14
    for code in codes:
        sentence = policy_reasons.plain(code)
        assert code in policy_reasons.REASONS, f"{code} has no plain sentence"
        assert sentence.endswith(".") and not re.search(r"[a-z]_[a-z]", sentence), sentence
        assert "brake_" not in sentence and "model_only" not in sentence
    assert policy_reasons.plain("something_new").startswith("Needs a person")
    assert "model-read evidence" in policy_reasons.plain("model_only_or_unverified_evidence")
    assert policy_reasons.plain(
        "check_unavailable", "Compensation history is not checked here."
    ).endswith("compensation history is not checked here.")


# --- the model-read guard -------------------------------------------------------------------------


def assessment(**overrides):
    reads = [
        {"requirement": name, "status": "success", "source_id": "postgres-" + name, "value": True}
        for name in REQUIREMENTS
    ]
    for record in reads:
        record.update(overrides.get(record["requirement"], {}))
    return {"read_tools": reads, "facts": dict.fromkeys(REQUIREMENTS, True)}


def test_only_system_of_record_reads_count_as_verified():
    from decisionops.store.approval_automation import model_read_basis

    assert model_read_basis(assessment()) == []
    # A condition read by a model (a photo, a carrier note, a message) is flagged, however confident.
    flagged = assessment(
        loss_confirmed={"source_id": "model-read:carrier-note", "confidence": 0.99}
    )
    assert model_read_basis(flagged) == ["loss_confirmed"]
    # A "met" condition that no recorded read supports is flagged too; an unknown one is not.
    missing = assessment()
    missing["read_tools"] = [r for r in missing["read_tools"] if r["requirement"] != "paid"]
    assert model_read_basis(missing) == ["paid"]
    missing["facts"]["paid"] = None
    assert model_read_basis(missing) == []
    assert model_read_basis(None) == []


def test_a_model_read_basis_sends_the_case_to_a_person_with_that_reason():
    outcome = evaluate(POLICY, **{**GOOD, "model_only": True})
    assert outcome == {"decision": "manual", "reason": "model_only_or_unverified_evidence"}
    assert policy_reasons.plain(outcome["reason"]).startswith("Needs human: model-read evidence")


def test_a_model_read_carrier_confirmed_lost_never_auto_approves(shop, monkeypatch):
    from decisionops.store import approval_automation

    turn_on(shop, customer_daily_count=5)
    proposals(shop, ORDERS[:2])
    real = approval_automation.recheck

    def read_by_a_model(connection, proposal_id, now):
        check = real(connection, proposal_id, now)
        for record in check["current_assessment"]["read_tools"]:
            if record["requirement"] == "loss_confirmed":
                # The same "lost" answer, but read from a carrier note by a model, at full confidence.
                record["source_id"] = "model-read:carrier-note"
                record["details"] = {"confidence": 1.0}
        return check

    monkeypatch.setattr(approval_automation, "recheck", read_by_a_model)
    decision = step(shop)
    assert decision["decision"] == "manual"
    assert decision["reason"] == "model_only_or_unverified_evidence"
    assert (
        versions(shop)["mode"] == "on"
    )  # not a brake: the policy is still on, this case is for a person
    with shop.connect() as c:
        approved = c.exec_driver_sql(
            "SELECT count(*) FROM commerce_policy_approval_ledger"
        ).scalar_one()
    assert approved == 0
    # The control: the real, system-of-record read approves the same kind of case.
    monkeypatch.setattr(approval_automation, "recheck", real)
    assert step(shop)["decision"] == "approve"


# --- the hourly rate brake -----------------------------------------------------------------------


LIMITS = brakes.settings({"hourly_count": 5})


def test_the_rate_spike_rule():
    assert brakes.spike(LIMITS, {"hour_count": 4, "week_hourly_avg": 0}) is None
    assert brakes.spike(LIMITS, {"hour_count": 5, "week_hourly_avg": 0}) == "rate_spike"
    # Three times the 7-day hourly average, once there are at least three this hour.
    assert brakes.spike(LIMITS, {"hour_count": 2, "week_hourly_avg": 0.5}) == "rate_spike"
    assert (
        brakes.spike(LIMITS, {"hour_count": 1, "week_hourly_avg": 0.1}) is None
    )  # only two this hour
    assert brakes.spike(LIMITS, {"hour_count": 2, "week_hourly_avg": 2}) is None
    assert (
        brakes.spike(LIMITS, {"hour_count": 2, "week_hourly_avg": 0}) is None
    )  # no history: limit only


def test_the_default_hourly_limit_is_five_and_does_not_change_the_other_caps():
    assert brakes.BRAKE_DEFAULTS["hourly_count"] == 5
    assert brakes.BRAKE_DEFAULTS["daily_count"] == 20
    assert brakes.BRAKE_DEFAULTS["daily_total_minor"] == 30000
    assert brakes.BRAKE_DEFAULTS["customer_daily_count"] == 1
    assert brakes.BRAKE_DEFAULTS["undo_pause_threshold"] == 3


def test_an_hourly_limit_pauses_to_shadow_audited_and_the_next_hour_is_free(shop):
    from decisionops.store import approval_brakes

    on = turn_on(shop, hourly_count=1, customer_daily_count=5)
    proposals(shop, ORDERS)
    assert step(shop)["decision"] == "approve"
    second = step(shop)
    assert second["decision"] == "manual" and second["reason"] == "brake_rate_spike"
    paused = versions(shop)
    assert paused["mode"] == "shadow" and paused["version"] == on["version"] + 1
    assert paused["actor"] == "system:brake:rate_spike"
    assert paused["activation"]["brake"]["reason"] == "rate_spike"
    with shop.connect() as c:
        notice = approval_brakes.notices(c, STORE)[0]
    assert notice["details"]["reason"] == "rate_spike" and notice["recipient"] == "manager"
    # Only the last hour counts: two hours later the same limit allows one more (policy switched back on).
    with shop.connect() as c:
        usage = approval_brakes.usage(c, STORE, None, AT + timedelta(hours=2))
    assert usage["hour_count"] == 0 and usage["count"] == 1


def test_an_hourly_limit_set_by_a_manager_is_validated_and_saved(shop):
    from decisionops.store.approval_settings import DEFAULT_RULES, save

    with shop.begin() as c:
        with pytest.raises(ValueError, match="hourly_count"):
            save(c, STORE, "manager", "shadow", {**DEFAULT_RULES, "hourly_count": 0}, 0)
        saved = save(c, STORE, "manager", "shadow", {**DEFAULT_RULES, "hourly_count": 7}, 0)
    assert saved["rules"]["hourly_count"] == 7


# --- what staff see ------------------------------------------------------------------------------


def set_policy(engine, mode, **rules):
    from decisionops.store.approval_settings import DEFAULT_RULES, current, save

    with engine.begin() as c:
        version = current(c, "demo-store")["version"]
        return save(c, "demo-store", "copilot-manager", mode, {**DEFAULT_RULES, **rules}, version)


def test_staff_see_why_a_proposal_waits_for_a_person_in_the_card_and_the_reply(copilot_app):
    engine, api = copilot_app
    set_policy(engine, "shadow", limit_minor=100)  # the tote costs 29.00: above this limit
    say = chat(api, MANAGER)
    case_id = say("Investigate FR-10504")["cards"][0]["case_id"]
    drain(engine)
    reply = say("Investigate FR-10504")
    proposal = next(card for card in reply["cards"] if card["type"] == "proposal")
    expected = policy_reasons.plain("value_outside_policy")
    assert proposal["policy_note"] == expected
    assert expected in reply["text"]
    assert case_id == proposal["case_id"]
    assert "value_outside_policy" not in reply["text"] and "_" not in proposal["policy_note"]


def test_no_policy_note_while_the_policy_is_off_or_when_it_would_approve(copilot_app):
    engine, api = copilot_app
    say = chat(api, MANAGER)
    say("Investigate FR-10504")
    drain(engine)
    off = next(c for c in say("Investigate FR-10504")["cards"] if c["type"] == "proposal")
    assert off["policy_note"] is None
    set_policy(engine, "shadow")
    shadow = next(c for c in say("Investigate FR-10504")["cards"] if c["type"] == "proposal")
    assert shadow["policy_note"] is None  # it would approve: nothing to explain

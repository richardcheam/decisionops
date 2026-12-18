import json
import os

import pytest

from evals.impact import report, simulate

ROOT = simulate.ROOT


def saved():
    return json.loads((ROOT / simulate.SAVED_PATH).read_text())


def test_the_saved_month_replays_exactly_from_its_saved_decisions():
    """The simulation is a pure function of the saved product decisions, the assumptions and the seed."""
    data = saved()
    replay = simulate.simulate(
        data["decisions"], data["investigation_cost_usd"], data["abuse_flag_rates"], data["seed"]
    )
    assert json.loads(json.dumps(replay)) == data["simulation"]


def test_every_case_has_a_decision_made_by_the_product_and_none_is_outside_the_written_policy():
    data = saved()
    for name, assumptions in simulate.ASSUMPTIONS.items():
        for case in simulate.population(assumptions, data["seed"]):
            assert simulate.key(case["setup"]) in data["decisions"], name
    assert not any(d["outside_allowed"] for d in data["decisions"].values())


def test_abusive_claims_are_customer_reported_and_pass_every_check_on_paper():
    for assumptions in simulate.ASSUMPTIONS.values():
        cases = simulate.population(assumptions)
        abusive = [c for c in cases if c["abusive"]]
        assert abusive and all(c["kind"] in simulate.CUSTOMER_REPORTED for c in abusive)
        for case in abusive:
            setup = case["setup"]
            assert (
                setup["payment"] == "paid"
                and setup["policy"] == "allows"
                and setup["stock"] == "available"
            )
            assert setup["history"] == "none" and setup["fulfilment"] == "complete"


def test_the_policy_in_automatic_approves_only_what_the_written_policy_automates():
    data = saved()
    for key, decision in data["decisions"].items():
        if decision["shadow_decision"] == "would_approve":
            assert decision["oracle_automatable"], key
            assert (
                json.loads(key)["claim"] == "not_received"
                and json.loads(key)["carrier"] == "fresh_lost"
            )
    for name, run in data["simulation"].items():
        results = run["results"]
        assert results["manual"]["auto_approved"] == 0 and results["test_run"]["auto_approved"] == 0
        assert results["automatic"]["auto_approved"] > 0, name


def test_decisionops_never_pays_more_abuse_than_the_manual_team_and_the_manual_team_costs_no_model_money():
    for name, run in saved()["simulation"].items():
        results = run["results"]
        assert results["manual"]["model_cost_usd"] == 0
        for mode in ("test_run", "automatic"):
            assert results[mode]["wrongly_paid_eur"] <= results["manual"]["wrongly_paid_eur"], (
                name,
                mode,
            )
        assert (
            results["automatic_with_abuse_flag"]["wrongly_paid_eur"]
            <= results["automatic"]["wrongly_paid_eur"]
        )
        assert results["manual"]["detected_before_customer_wrote"] == 0
        assert results["automatic"]["detected_before_customer_wrote"] > 0


def test_the_readme_line_is_the_saved_central_result():
    data = saved()
    hours, euros = report.savings(data)["central"]
    line = report.headline()
    assert f"{hours:.1f} staff hours and €{euros:,.0f} per 1,000 orders" in line
    assert "assumption" in line


def test_every_assumption_is_printed_with_the_result():
    text = report.render()
    for label in (
        "Staff minutes to work a case from nothing",
        "Share of abusive claims a person catches",
        "Carrier acceptance",
    ):
        assert label in text
    assert "no cited source" in text


def test_the_product_decides_the_cases_the_month_is_built_from():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    clean = {
        "claim": "not_received",
        "carrier": "fresh_lost",
        "payment": "paid",
        "fulfilment": "complete",
        "history": "none",
        "stock": "available",
        "policy": "allows",
        "staff_verified": True,
        "unit_price_minor": 2500,
        "units": 1,
    }
    cases = [
        {"setup": clean},
        {"setup": {**clean, "unit_price_minor": 9000}},
        {"setup": {**clean, "policy": "denies"}},
        {"setup": {**clean, "claim": "damaged", "carrier": "delivered"}},
    ]
    decisions = simulate.product_decisions(cases, url)
    cheap, dear, denied, damaged = (decisions[simulate.key(c["setup"])] for c in cases)
    assert cheap["state"] == "ready" and cheap["shadow_decision"] == "would_approve"
    assert dear["state"] == "ready" and dear["shadow_decision"] == "manual"
    assert denied["state"] != "ready" and denied["action"] is None
    assert damaged["state"] == "ready" and damaged["shadow_decision"] == "manual"
    assert not any(d["outside_allowed"] for d in decisions.values())

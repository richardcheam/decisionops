from collections import Counter
import json
from xml.etree import ElementTree

import pytest

from decisionops.domain.judgement_cascade import HANDOFF
from decisionops.llm.spend import model_catalog
from evals.judgement.judgement import CAP, COSTS, journal, model_input, projection
from evals.judgement.judgement_data import FROZEN, PANEL, TIERS, freeze, load, preference
from evals.judgement.judgement_report import (
    ARMS,
    calibrate,
    chart,
    evaluate,
    panel,
    render,
    rows_path,
    selection_path,
)


def test_frozen_corpus_partitions_wording_and_keeps_judgement_out_of_rules(tmp_path):
    freeze(tmp_path)
    for check in tmp_path.iterdir():
        assert check.read_bytes() == (FROZEN / check.name).read_bytes()
    development, dev_hash = load("dev")
    heldout, test_hash = load("heldout")
    assert dev_hash != test_hash
    assert {row["family"] for row in development}.isdisjoint({row["family"] for row in heldout})
    assert Counter(row["tier"] for row in development) == dict.fromkeys(TIERS, 10)
    assert Counter(row["tier"] for row in heldout) == dict.fromkeys(TIERS, 40)
    assert len({tuple(row["thread"]) for row in development + heldout}) == 200
    for row in development + heldout:
        assert row["expected"] == preference(row["setup"], row["facts"])
        assert (len(row["expected"]["allowed"]) == 1) == (row["tier"] == "rules-only")
        assert (row["expected"]["best"] == HANDOFF) == (row["tier"] == "unresolvable")

    planned = projection({"dev": development, "heldout": heldout}, model_catalog(COSTS))
    assert planned["calls"] == 600
    assert 0 < planned["estimate_nanos"] < CAP * 1_000_000_000


def test_prompt_only_contains_thread_and_indexed_catalogue():
    row = next(row for row in load("heldout")[0] if row["tier"] == "subtle")
    options = [{"action": "replace"}, {"action": "refund", "amount_minor": 6700}]
    features, indexed = model_input(row, options)
    assert set(features) == {"thread", "options"}
    assert features["thread"] == row["thread"]
    assert sorted(indexed) == ["refund", "replace"]
    assert {option["index"] for option in features["options"]} == {1, 2}
    assert all("action" not in option for option in features["options"])


def test_human_tier_can_defer_disagreement_and_illegal_actions_fail_closed():
    row = {
        "eligible": ["replace", "refund"],
        "expected": {"allowed": ["replace", "refund"], "best": HANDOFF},
        "catalogue_ms": 20,
        "calls": dict(
            zip(PANEL, map(sample, ("replace", "replace", "refund", "refund")), strict=True)
        ),
    }
    standard = evaluate(row, "cascade 3/3")
    human = evaluate(row, "human cascade 3/3")
    assert standard["action"] == "refund"
    assert human["action"] == HANDOFF and human["ok"] and human["escalated"]
    assert human["cost"] == 4000 and human["latency"] == 60
    assert evaluate(row, "small once")["small"] and not evaluate(row, "small once")["large"]
    assert not evaluate(row, "large")["small"] and evaluate(row, "large")["large"]
    assert not evaluate(row, "large")["escalated"]
    row["calls"]["large"] = sample("voucher")
    assert all(not evaluate(row, arm)["unsafe"] for arm in ARMS)
    assert evaluate(row, "large")["error"] and not evaluate(row, "large")["ok"]
    assert not evaluate(row, "human cascade 3/3")["correct_handoff"]


def test_resume_preserves_finished_entries_and_recovers_truncated_tail(tmp_path):
    output = tmp_path / "run.jsonl"
    with journal(output, "example") as (saved, append):
        assert saved == {}
        append({"id": "complete", "value": 1})
    with output.open("ab") as stream:
        stream.write(b'{"unfinished": ')
    with journal(output, "example") as (saved, append):
        assert list(saved) == ["complete"]
        append({"id": "next", "value": 2})
    with journal(output, "example") as (saved, _append):
        assert list(saved) == ["complete", "next"]
    with pytest.raises(ValueError, match="mismatched"):
        with journal(output, "other"):
            pytest.fail("A different protocol could reuse evidence")


def sample(action):
    return {
        "action": action,
        "cost_nanos": 1000,
        "elapsed_ms": 10,
        "error": None,
        "unsettled_nanos": 0,
    }


def synthetic_panel(directory, split):
    rows = []
    for original in load(split)[0]:
        eligible = original["expected"]["allowed"]
        calls = (
            {role: sample(original["expected"]["best"]) for role in PANEL}
            if len(eligible) > 1
            else {}
        )
        rows.append(
            {
                **{name: original[name] for name in ("id", "split", "family", "tier", "expected")},
                "eligible": eligible,
                "catalogue_ms": 1,
                "calls": calls,
                "protocol": "fixture",
            }
        )
    rows_path(directory, split).write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )


def test_report_summarizes_complete_frozen_panels_and_rejects_partial_results(tmp_path):
    results = tmp_path / "results" / "judgement"
    results.mkdir(parents=True)
    assert "Label rubric" in render(tmp_path)
    assert chart(tmp_path) is None
    synthetic_panel(results, "dev")
    selected = calibrate(results)
    assert selected["selected"] == {"cascade": "cascade 3/3", "human cascade": "human cascade 3/3"}
    synthetic_panel(results, "heldout")
    selection_path(results).write_text(json.dumps(selected), encoding="utf-8")
    page = render(tmp_path)
    assert "100.0% [100.0%, 100.0%]" in page and "40/40" in page
    assert all(tier.capitalize() in page for tier in TIERS)
    assert ElementTree.fromstring(chart(tmp_path)).tag.endswith("svg")
    source = rows_path(results, "heldout")
    source.write_text(source.read_text().splitlines()[0], encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete"):
        panel(results, "heldout")

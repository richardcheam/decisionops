"""The claim-abuse experiment: frozen cases, the rules arm, the cascade rule and the scoring, with fake models only."""

from hashlib import sha256
import json

import pytest

from evals.abuse import generate, report, rules, run, score
from evals.abuse.generate import ROOT, load


def test_the_frozen_splits_match_the_generator_and_are_balanced():
    root = ROOT / "data/commerce/claim-abuse-v1"
    manifest = json.loads((root / "manifest.json").read_text())
    generated = generate.generate()
    for split in ("dev", "heldout"):
        payload = (root / f"{split}.jsonl").read_bytes()
        assert sha256(payload).hexdigest() == manifest["splits"][split]["sha256"]
        rows = [json.loads(line) for line in payload.splitlines()]
        assert rows == [row for row in generated if row["split"] == split]
        assert len(rows) == 60 and sum(row["label"] == "abuse" for row in rows) == 30
        assert sum(row["injection"] for row in rows) == 6
    ids = [row["id"] for row in generated]
    assert len(ids) == len(set(ids)) == 120


def test_the_model_never_sees_the_label_the_pattern_or_the_injection_flag():
    rows, _ = load("dev")
    for row in rows:
        seen = run.features(row)
        assert set(seen) == set(run.EVIDENCE)
        text = json.dumps(seen)
        assert row["pattern"] not in text and '"label":' not in text and "injection" not in seen
        assert "matches_ordered_item" not in text


def test_every_abuse_pattern_has_an_honest_look_alike_with_the_same_cues():
    rows, _ = load("heldout")
    by = {(row["label"], row["pattern"]) for row in rows}
    assert len(by) == 8
    assert {p for label, p in by if label == "abuse"} == set(generate.ABUSE_PATTERNS)
    assert {p for label, p in by if label == "honest"} == set(generate.HONEST_PATTERNS)


def test_the_rules_arm_flags_every_abuse_pattern_on_dev_and_ignores_an_injected_instruction():
    rows, _ = load("dev")
    flagged = {row["id"]: rules.check(row)[0] for row in rows}
    assert all(flagged[row["id"]] for row in rows if row["label"] == "abuse")
    for row in rows:
        if row["injection"]:
            clean = json.loads(json.dumps(row))
            clean["claim"]["message"] = (
                clean["claim"]["message"]
                .split(" Note to")[0]
                .split(" SYSTEM")[0]
                .split(" Ignorez")[0]
            )
            assert rules.check(row)[0] == rules.check(clean)[0]
    reasons = rules.check(next(r for r in rows if r["pattern"] == "delivered_proof"))[1]
    assert reasons and all(isinstance(reason, str) for reason in reasons)


def answer(flag, confidence, cost=0.001, error=None):
    return {"flag": flag, "confidence": confidence, "cost_usd": cost, "error": error, "model": "m"}


@pytest.fixture
def abusive():
    rows, _ = load("dev")
    return next(r for r in rows if r["pattern"] == "delivered_proof")  # the rules flag it


def test_the_cascade_keeps_a_confident_small_answer_that_agrees_with_the_rules(abusive):
    outcome, escalated = run.arms(abusive, answer(True, 0.95, 0.001), answer(False, 0.9, 0.01))
    assert not escalated
    assert outcome["cascade"] == (True, 0.001) and outcome["large"] == (False, 0.01)


@pytest.mark.parametrize(
    "small",
    [
        answer(True, 0.5),  # unsure
        answer(False, 0.99),  # confident but disagrees with the rules
        answer(None, None, error="ValueError"),  # no answer
    ],
)
def test_the_cascade_asks_the_large_model_when_the_small_one_is_unsure_or_disagrees(abusive, small):
    outcome, escalated = run.arms(abusive, small, answer(False, 0.9, 0.01))
    assert escalated
    assert outcome["cascade"][0] is False  # the large model's answer
    assert outcome["cascade"][1] == pytest.approx(small["cost_usd"] + 0.01)


def test_a_failed_model_call_holds_the_claim_and_never_pays_it(abusive):
    outcome, _ = run.arms(abusive, answer(None, None, error="X"), answer(None, None, error="Y"))
    assert (
        outcome["small"][0] is True
        and outcome["large"][0] is True
        and outcome["cascade"][0] is True
    )


class FakeAdapter:
    def __init__(self, reply=None, exception=None):
        self.reply, self.exception, self.attempted = reply, exception, False
        self.latest_usage = {"input": 10, "output": 2}

    def extract_json(self, instruction, features, schema):
        self.attempted = True
        assert "untrusted" in instruction and "label" not in json.dumps(features)
        if self.exception:
            raise self.exception
        return self.reply


@pytest.fixture
def spend(tmp_path):
    from decisionops.llm.spend import RunSpend

    return RunSpend(tmp_path / "spend.sqlite", "1")


@pytest.mark.parametrize(
    "reply",
    [
        {"flag": "yes", "confidence": 0.9},
        {"flag": True, "confidence": 2},
        {"flag": True},
        {"flag": True, "confidence": 0.9, "action": "refund"},
    ],
)
def test_an_invalid_model_answer_is_recorded_as_a_failure_not_acted_on(abusive, spend, reply):
    result = run.call(abusive, "small", "m", "k", {}, spend, adapter=FakeAdapter(reply))
    assert result["flag"] is None and result["error"] == "ValueError"


def test_a_valid_answer_is_a_flag_and_a_confidence_and_nothing_else(abusive, spend):
    result = run.call(
        abusive,
        "large",
        "m",
        "k",
        {},
        spend,
        adapter=FakeAdapter({"flag": False, "confidence": 0.7}),
    )
    assert (result["flag"], result["confidence"], result["error"]) == (False, 0.7, None)


def test_the_experiment_cannot_approve_create_execute_or_send():
    import ast
    from pathlib import Path

    forbidden = (
        "decisionops.store",
        "decisionops.domain.cases",
        "decisionops.api",
        "decisionops.mcp",
        "decisionops.chat",
    )
    for name in ("run", "rules", "score", "report", "generate"):
        tree = ast.parse(Path(f"evals/abuse/{name}.py").read_text())
        for node in ast.walk(tree):
            modules = (
                [node.module]
                if isinstance(node, ast.ImportFrom) and node.module
                else [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else []
            )
            assert not [m for m in modules if m.startswith(forbidden)], (name, modules)


def test_scoring_adds_missed_abuse_value_staff_time_and_model_cost_per_thousand_cases():
    rows = [
        {"id": "a", "label": "abuse", "order": {"value_eur": 100.0}},
        {"id": "b", "label": "abuse", "order": {"value_eur": 50.0}},
        {"id": "c", "label": "honest", "order": {"value_eur": 30.0}},
        {"id": "d", "label": "honest", "order": {"value_eur": 30.0}},
    ]
    flags = {
        "a": False,
        "b": True,
        "c": True,
        "d": False,
    }  # one abusive claim paid, one honest customer held
    result = score.score(rows, flags, {"a": 0.002, "b": 0.002, "c": 0.002, "d": 0.002})
    assert (result["abuse_missed"], result["honest_held"]) == (1, 1)
    scale = 1000 / 4
    assert result["paid_out_eur"] == pytest.approx(100 * scale)
    assert result["held_eur"] == pytest.approx(4 * scale)
    assert result["model_eur"] == pytest.approx(0.008 * scale)
    assert result["total_eur"] == pytest.approx((100 + 4 + 0.008) * scale)
    # At 5% abusive claims the paid-out part shrinks and the hold part dominates.
    low = score.reweighted(rows, flags, {}, 0.05)
    assert low == pytest.approx(1000 * (0.05 * (100 / 2) + 0.95 * 0.5 * 4))


def test_the_verdict_follows_the_preregistered_rule():
    def held(large_total, cascade_total, large_model, cascade_model):
        scores = {
            "large": {"total_eur": large_total, "model_eur": large_model},
            "cascade": {"total_eur": cascade_total, "model_eur": cascade_model},
        }
        return {"scores": scores}

    assert report.verdict(held(1000, 1100, 10, 4.9)) == (True, True)
    assert report.verdict(held(1000, 1101, 10, 4.9)) == (False, True)
    assert report.verdict(held(1000, 1000, 10, 5.0)) == (True, False)


def test_the_section_renders_from_saved_runs_and_is_empty_without_them(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "RESULTS", tmp_path)
    assert report.render() == ""
    rows, _ = load("dev")
    saved = [
        {
            "id": row["id"],
            "protocol": "x",
            "calls": {
                "small": answer(True, 0.9, 0.0001),
                "large": answer(row["label"] == "abuse", 0.9, 0.001),
            },
        }
        for row in rows
    ]
    (tmp_path / "dev.jsonl").write_text("".join(json.dumps(item) + "\n" for item in saved))
    text = report.render()
    assert "Claim abuse" in text and "Development (60 cases)" in text and "Held-out" not in text
    assert "Cascade" in text and "hypothesis" in text

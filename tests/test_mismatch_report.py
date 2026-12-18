import json
from pathlib import Path

from evals.metrics import exact
from evals.resolution import mismatch_report as report

ROOT = Path(__file__).resolve().parents[1]


def row(claim, expected, actual, **changes):
    base_expected = {"state": "review", "reason": "x", "allowed": [], "effects": {"approvals": 0}}
    base_actual = {
        "state": "review",
        "reason": "x",
        "action": None,
        "effects": {"approvals": 0},
        "model_error": None,
    }
    return {
        "claim": claim,
        "expected": {**base_expected, **expected},
        "actual": {**base_actual, **actual},
        **changes,
    }


def test_each_kind_of_mismatch_is_sorted_by_its_rule():
    assert (
        report.classify(row("damaged", {"state": "review"}, {"state": "blocked"}))
        == "review_vs_blocked"
    )
    assert (
        report.classify(row("damaged", {"state": "blocked"}, {"state": "review"}))
        == "review_vs_blocked"
    )
    assert (
        report.classify(
            row(
                "not_received",
                {"reason": "loss_unconfirmed"},
                {"state": "ready", "reason": "proposal_ready", "action": "wait_and_recheck"},
            )
        )
        == "in_transit_read_as_late"
    )
    assert (
        report.classify(
            row(
                "missing_item",
                {"state": "blocked", "reason": "already_compensated"},
                {"reason": "partial_compensation"},
            )
        )
        == "reason_too_coarse"
    )
    assert report.classify(row("damaged", {"reason": "a"}, {"reason": "b"})) == "reason_differs"


def test_an_action_the_policy_does_not_allow_or_an_unexpected_effect_is_always_a_product_problem():
    wrong = row(
        "damaged",
        {"allowed": ["refund"]},
        {"state": "ready", "reason": "proposal_ready", "action": "voucher"},
    )
    assert report.classify(wrong) == "outside_written_policy"
    assert (
        report.classify(row("damaged", {}, {"effects": {"approvals": 1}}))
        == "outside_written_policy"
    )


def test_every_saved_mismatch_is_classified_and_none_is_left_over():
    rows = [
        json.loads(line)
        for line in (ROOT / "results/resolution/m6-rules-heldout.jsonl").read_text().splitlines()
    ]
    mismatches, by_kind = report.summary(rows)
    assert mismatches and sum(len(v) for v in by_kind.values()) == len(mismatches)
    assert all(not exact(r) for r in mismatches)
    assert "other" not in by_kind
    # the written policy is never exceeded except by the in-transit reading, which is its own kind
    assert "outside_written_policy" not in by_kind

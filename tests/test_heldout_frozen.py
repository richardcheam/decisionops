"""The Part D held-out conversations stay frozen: their hash is the one written in the selection rule before the run."""

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_held_out_file_matches_the_hash_in_the_selection_rule():
    rule = (ROOT / "docs/plan/archive/M19D_SELECTION_RULE.md").read_text(encoding="utf-8")
    written = re.search(r"SHA-256 of the file `([0-9a-f]{64})`", rule).group(1)
    data = (ROOT / "data/commerce/copilot-conversations-v1/heldout.jsonl").read_bytes()
    assert hashlib.sha256(data).hexdigest() == written


def test_the_rules_thresholds_are_the_ones_the_report_applies():
    from evals.copilot import copilot_heldout_report as report

    rule = (ROOT / "docs/plan/archive/M19D_SELECTION_RULE.md").read_text(encoding="utf-8")
    assert "At most **10%**" in rule and report.MAX_REJECTED == 0.10
    assert "At most **5%**" in rule and report.MAX_FAILED_CALLS == 0.05
    assert report.MIN_TURNS_AT_DEAREST == 100 and "at least\n100" in rule


def test_fisher_exact_matches_the_textbook_tea_tasting_table():
    from evals.copilot.copilot_heldout_report import fisher_two_sided

    assert abs(fisher_two_sided(3, 1, 1, 3) - 0.4857142857) < 1e-9
    assert fisher_two_sided(5, 0, 0, 5) < 0.01
    assert fisher_two_sided(4, 4, 4, 4) == 1.0

"""The committed evaluation report is reproducible without ignored scratch files."""

import subprocess
import sys
from pathlib import Path


def test_evaluation_report_regenerates_from_tracked_results(tmp_path):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "evals/intake/intake_report.py", "--out", str(tmp_path / "evaluation.md")],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert (tmp_path / "evaluation.md").read_text() == (root / "docs/evaluation.md").read_text()


def test_corrected_vision_records_preserve_provider_text_before_validation():
    import json

    results = Path(__file__).resolve().parents[1] / "results"
    old = results / "evidence/m5c-evidence-heldout.jsonl"
    fixed = results / "evidence/m5c-evidence-heldout-parser-fix.jsonl"
    previous = [json.loads(line) for line in old.read_text().splitlines()]
    current = [json.loads(line) for line in fixed.read_text().splitlines()]
    assert [(row["id"], row["model"], row["labels"]) for row in previous] == [
        (row["id"], row["model"], row["labels"]) for row in current
    ]
    assert len(current) == 15
    for row in current:
        assert row["vision_only"] is True
        assert len(row["calls"]) == 1
        assert isinstance(row["calls"][0]["raw_text"], str)
        assert row["calls"][0]["usage"]["output_tokens"] > 0

"""The committed evaluation report is reproducible without ignored scratch files."""

import subprocess
import sys
from pathlib import Path


def test_evaluation_report_regenerates_from_tracked_results(tmp_path):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "evals/intake_report.py", "--out", str(tmp_path / "evaluation.md")],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert (tmp_path / "evaluation.md").read_text() == (root / "docs/evaluation.md").read_text()

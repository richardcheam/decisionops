"""Print a one-line résumé entry from the frozen evaluation results."""

from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.portfolio_report import cv_line

if __name__ == "__main__":
    print(cv_line())

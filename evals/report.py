"""Regenerate the evaluation page, README summary and measured reliability chart."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.cascade_report import chart as cascade_chart
from evals.end_state_report import ROOT, accuracy_table, pass_chart, read_study
from evals.intake_report import main as render_report
from evals.judgement_report import chart as judgement_chart
from evals.router_metrics import chart as router_chart

START = "<!-- evaluation-summary:start -->"
END = "<!-- evaluation-summary:end -->"


def summary_readme(text, study):
    table = (
        "### Delivery resolution benchmark\n\n"
        + accuracy_table(study)
        + "\n\n[Methods and results](docs/evaluation.md)"
    )
    block = START + "\n" + table + "\n" + END
    if START in text:
        before, remainder = text.split(START, 1)
        _, after = remainder.split(END, 1)
        return before + block + after
    return text.rstrip() + "\n\n" + block + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Compare generated output without updating files"
    )
    args = parser.parse_args()
    with TemporaryDirectory() as sandbox:
        report = Path(sandbox) / "evaluation.md"
        render_report(["--out", str(report)])
        outputs = {ROOT / "docs/evaluation.md": report.read_text()}
    cascade = cascade_chart()
    if cascade:
        outputs[ROOT / "docs/assets/cascade-pareto.svg"] = cascade
    judgement = judgement_chart()
    if judgement:
        outputs[ROOT / "docs/assets/judgement-pareto.svg"] = judgement
    router = router_chart()
    if router:
        outputs[ROOT / "docs/assets/router-reliability.svg"] = router
    study = read_study()
    if study:
        readme = ROOT / "README.md"
        outputs[readme] = summary_readme(readme.read_text(), study)
        outputs[ROOT / "docs/assets/end-state-pass-k.svg"] = pass_chart(study)
    for path, value in outputs.items():
        if args.check:
            if not path.exists() or path.read_text() != value:
                raise SystemExit(
                    f"Regenerate {path.relative_to(ROOT)} with python3 -m evals.report"
                )
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value)


if __name__ == "__main__":
    main()

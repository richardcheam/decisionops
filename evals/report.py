"""Regenerate the evaluation page, README summary and measured reliability chart."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.cascade_report import chart as cascade_chart
from evals.end_state_report import ROOT, pass_chart, read_study
from evals.intake_report import main as render_report
from evals.portfolio_report import (
    detailed as detailed_headlines,
    render as render_portfolio,
    replace_section,
)
from evals.judgement_report import chart as judgement_chart
from evals.router_metrics import chart as router_chart


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Compare generated output without updating files"
    )
    args = parser.parse_args()
    with TemporaryDirectory() as sandbox:
        report = Path(sandbox) / "evaluation.md"
        render_report(["--out", str(report)])
        outputs = {
            ROOT / "docs/evaluation.md": report.read_text().rstrip("\n")
            + "\n\n"
            + detailed_headlines()
        }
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
        writeup = ROOT / "docs/writeup.md"
        headlines, external, table, measured = render_portfolio()
        text = replace_section(readme.read_text(), "portfolio-headlines", headlines)
        text = replace_section(text, "portfolio-retail", external)
        outputs[readme] = replace_section(text, "evaluation-summary", table)
        outputs[writeup] = replace_section(writeup.read_text(), "portfolio-writeup", measured)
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

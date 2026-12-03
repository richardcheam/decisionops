"""Render held-out intake scores from the saved model outputs."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path

from evidence_report import summarize
from intake_cases import ROOT
from intake_score import score


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "predictions",
        type=Path,
        nargs="?",
        default=Path(__file__).resolve().parents[1] / "results/intake-heldout-v3.jsonl",
    )
    parser.add_argument("--out", type=Path, default=ROOT.parents[2] / "docs/evaluation.md")
    args = parser.parse_args()
    records = [
        json.loads(line) for line in args.predictions.read_text(encoding="utf-8").splitlines()
    ]
    versions = {row.get("dataset", "v1") for row in records}
    if len(versions) != 1 or not versions <= {"v1", "v2", "v3"}:
        raise ValueError("A report must contain one frozen dataset version")
    version = versions.pop()
    root = ROOT.with_name("intake-" + version)
    expected = [
        json.loads(line)
        for line in (root / "heldout.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    if [(row["id"], row["gold"]) for row in records] != [
        (row["id"], row["gold"]) for row in expected
    ]:
        raise ValueError("The predictions must cover the complete frozen held-out split once")

    models = {row.get("model", "qwen35-local:2b") for row in records}
    if len(models) != 1:
        raise ValueError("A report must contain one model configuration")
    model = models.pop()
    results = score(records)
    lines = [
        "# Evaluation",
        "",
        "## Customer intake",
        "",
        "DecisionOps asks a local model to extract a claim from a delivery message. "
        "It checks the response schema and requires each finding to quote the customer. "
        "The application resolves the parcel against the customer's orders and waits for an explicit submission.",
        "",
        f"The held-out run used `{model}` through the product adapter on {results['rows']} "
        "fictional English and French messages. Entire wording families were assigned to one split. "
        "Field scores pool exact positive matches across the held-out examples. "
        "The scorer ignores letter case and accepts order numbers with or without the leading hash.",
        "",
        "| Field | Precision | Recall | F1 | Reference values |",
        "|---|---:|---:|---:|---:|",
    ]
    for field, metrics in results["fields"].items():

        def percent(key):
            value = metrics[key]
            return f"{value:.0%}" if value is not None else "Undefined"

        lines.append(
            f"| {field.replace('_', ' ').capitalize()} | {percent('precision')} | "
            f"{percent('recall')} | {percent('f1')} | {metrics['tp'] + metrics['fn']} |"
        )
    lines.extend(
        [
            "",
            f"The simulated follow-up rate was {results['follow_up_rate']:.0%} "
            f"({results['follow_up_count']} of {results['rows']}). "
            f"The fixture expected {results['expected_follow_up_count']} follow-ups.",
            "",
        ]
    )
    for outcome, count in results["outcomes"].items():
        lines.append(f"- {outcome.replace('_', ' ').capitalize()}: {count}")
    lines.extend(
        [
            "",
            "These tests use generated messages from a small set of wording families. They do not measure "
            "performance on real customer messages. The reported field scores cover the fields with frozen "
            "labels. Evidence scores require agreement with the reference source quote.",
            "",
            "Reproduce locally with the installed model running.",
            "",
            "```bash",
            f"uv run --locked --group commerce python evals/intake_score.py --dataset {version} --split heldout --out runs/intake-heldout.jsonl --resume",
            "python3 evals/intake_report.py",
            "```",
            "",
        ]
    )
    if version == "v3":
        evidence = Path(__file__).resolve().parents[1] / "results/m5c-evidence-heldout.jsonl"
        table = StringIO()
        with redirect_stdout(table):
            summarize(
                [json.loads(line) for line in evidence.read_text(encoding="utf-8").splitlines()]
            )
        lines.extend(
            [
                "## Carrier evidence and images",
                "",
                "The held-out fixture uses fictional carrier notes, rendered proof-of-delivery slips, and illustrated damage examples. The runner scores exact field matches. Missing and rejected outputs count as incorrect. The samples are small and should not be used to estimate performance on production attachments.",
                "",
                "Both Bedrock vision profiles received the same images from Stockholm. This run used the direct vision fallback because a local Tesseract executable was unavailable. The separate OCR path has a fake-model routing test. Neither vision profile returned usable damage findings on these examples. The proof-of-delivery results are stronger, with failures retained in the denominator.",
                "",
                table.getvalue().rstrip(),
                "",
                "Regenerate the tables with `uv run --locked --all-groups python evals/evidence_score.py --summary --out results/m5c-evidence-heldout.jsonl`. Settled token usage and illustrative catalog estimates are saved per observation. The report omits USD totals pending independent verification of the EU profile rates. [AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)",
                "",
            ]
        )
    args.out.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()

"""Render frozen assistant diagnostics without importing application dependencies."""

import argparse
import json
from math import ceil
from pathlib import Path
from statistics import median

from evals.copilot.staff_assistant_audit import render as render_miss_audit

ROOT = Path(__file__).resolve().parents[2]
BEDROCK_RESULTS = {
    "baseline": "copilot/m9-assistant-bedrock.jsonl",
    "revised": "copilot/m9-assistant-bedrock-revised.jsonl",
}
BEDROCK_MODELS = {
    "eu.amazon.nova-micro-v1:0": "Bedrock Nova Micro",
    "mistral.devstral-2-123b": "Bedrock Devstral 2 123B",
}


def load_rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def validate_bedrock(rows, root):
    cases = load_rows(root / "data/commerce/staff-assistant-v1.jsonl")
    expected = {(row["id"], model) for row in cases for model in BEDROCK_MODELS}
    actual = {(row["id"], row["model"]) for row in rows}
    if len(actual) != len(rows) or actual != expected:
        raise ValueError("Expected one result per frozen question and model")
    if len({row["protocol"] for row in rows}) != 1:
        raise ValueError("Expected a single development protocol")
    if any(
        not row["calls"]
        or any(not call["attempted"] or call["usage"] is None for call in row["calls"])
        for row in rows
    ):
        raise ValueError("Incomplete provider turns cannot be frozen as model outcomes")


def freeze(source, revision):
    rows = load_rows(source)
    validate_bedrock(rows, ROOT)
    for row in rows:
        for call in row["calls"]:
            call.pop("raw_text", None)
    (ROOT / "results" / BEDROCK_RESULTS[revision]).write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    )


def metrics(label, rows):
    matched = sum(row["expected_fact_match"] for row in rows)
    rejected = sum(row["stop"] == "unsupported_grounding" for row in rows)
    fallback = sum(row["fallback"] for row in rows)
    return f"| {label} | {matched}/{len(rows)} | {rejected}/{len(rows)} | {fallback}/{len(rows)} |"


def draft_metrics(label, rows, draft_ids):
    drafts = [row for row in rows if row["id"] in draft_ids]
    present = sum(bool((row["answer"] or {}).get("draft")) for row in drafts)
    return f"| {label} | {present}/{len(drafts)} |"


def usage_metrics(label, rows):
    calls = [call for row in rows for call in row["calls"] if call["attempted"]]
    metered = [call for call in calls if call["cost_nanos"] is not None]
    input_tokens = sum(call["usage"]["input_tokens"] for call in metered)
    output_tokens = sum(call["usage"]["output_tokens"] for call in metered)
    cost = sum(sum(call["cost_nanos"].values()) for call in metered) / 1e9
    latencies = sorted(row["elapsed_ms"] / 1000 for row in rows)
    return (
        f"| {label} | {len(metered)}/{len(calls)} | {input_tokens:,} | {output_tokens:,} | "
        f"${cost:.6f} | {median(latencies):.2f}s | {latencies[ceil(0.95 * len(latencies)) - 1]:.2f}s |"
    )


def render(root=ROOT):
    files = (
        ("Scripted contract", "copilot/m9-assistant-scripted.jsonl"),
        ("Ollama initial schema", "copilot/m9-assistant-union.jsonl"),
        ("Ollama separate schemas", "copilot/m9-assistant-separated.jsonl"),
        ("Ollama answer guidance", "copilot/m9-assistant-final.jsonl"),
    )
    if not (root / "results" / files[-1][1]).exists():
        return ""
    lines = [
        "## Grounded staff assistant",
        "",
        "These diagnostics use the same frozen fictional questions and tool results. The scripted "
        "run checks the graph contract. The Ollama runs reuse the questions after two revisions, "
        "so they are diagnostic comparisons. The automated rubric checks specified text markers "
        "and can miss valid paraphrases. Tool fixtures supply canned replies keyed by tool name.",
        "",
        "| Run | Expected fact match or required fallback | Grounding rejections | Total fallbacks |",
        "|---|---:|---:|---:|",
    ]
    local_runs = {label: load_rows(root / "results" / file) for label, file in files}
    lines.extend(metrics(label, rows) for label, rows in local_runs.items())
    arms = {}
    protocols = set()
    for revision, file in BEDROCK_RESULTS.items():
        path = root / "results" / file
        if not path.exists():
            continue
        rows = load_rows(path)
        validate_bedrock(rows, root)
        if rows[0]["protocol"] in protocols:
            raise ValueError("Bedrock revisions must have distinct protocols")
        protocols.add(rows[0]["protocol"])
        for model, label in BEDROCK_MODELS.items():
            arms[f"{label}, {revision}"] = [row for row in rows if row["model"] == model]
    if arms:
        lines.extend(metrics(label, arm) for label, arm in arms.items())
        lines.extend(
            [
                "",
                "The Bedrock baseline reused the final Ollama prompts, schemas and fictional cases. "
                "Bedrock generated JSON from a text prompt through Converse. Ollama used its "
                "structured output API. The results compare the model and transport combinations "
                "on development questions.",
            ]
        )
        if len(protocols) > 1:
            # The frozen family IDs distinguish customer drafts from other case reads.
            draft_ids = {
                row["id"]
                for row in load_rows(root / "data/commerce/staff-assistant-v1.jsonl")
                if row["id"].startswith("staff-assistant-6-")
            }
            draft_arms = {"Ollama answer guidance": local_runs["Ollama answer guidance"], **arms}
            lines.extend(
                [
                    "",
                    "The revised prompts tell the planner which read supports a customer status "
                    "draft and which read lists overdue parcels. They tell the writer to preserve "
                    "the meaning of each count, use explicit totals when reporting totals and "
                    "keep internal staff checks out of customer drafts. The rerun reused the "
                    "development questions and scoring. It measures the combined revision on "
                    "these cases.",
                    "",
                    "A separate check counts returned customer draft fields on the draft requests. "
                    "Devstral drafts asked the customer to supply proof of delivery. The case read "
                    "identified missing evidence without assigning that responsibility to the "
                    "customer. The staff demo uses the baseline guidance with the dispatch example "
                    "removed. The table covers the baseline and the combined revision.",
                    "",
                    "| Run | Draft field returned |",
                    "|---|---:|",
                    *[draft_metrics(label, arm, draft_ids) for label, arm in draft_arms.items()],
                ]
            )
        lines.extend(
            [
                "",
                "| Bedrock run | Metered calls / attempts | Input tokens | Output tokens | Estimated USD | Median turn | P95 turn |",
                "|---|---:|---:|---:|---:|---:|---:|",
                *[usage_metrics(label, arm) for label, arm in arms.items()],
                "",
                "Costs use returned token usage and the checked-in Stockholm catalog rates. "
                "The Nova Micro rate is an illustrative console rate. Wall time includes planning, "
                "reads and the response. The historical Ollama run did not record timing or token usage. "
                "[AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)",
            ]
        )
    audit = render_miss_audit(root)
    if audit:
        lines.extend(["", audit])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze-bedrock", required=True, type=Path)
    parser.add_argument("--revision", choices=BEDROCK_RESULTS, required=True)
    args = parser.parse_args()
    freeze(args.freeze_bedrock, args.revision)


if __name__ == "__main__":
    main()

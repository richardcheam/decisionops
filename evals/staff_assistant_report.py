"""Render frozen assistant diagnostics without importing application dependencies."""

import argparse
import json
from math import ceil
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
BEDROCK_RESULTS = "m9-assistant-bedrock.jsonl"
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


def freeze(source):
    rows = load_rows(source)
    validate_bedrock(rows, ROOT)
    for row in rows:
        for call in row["calls"]:
            call.pop("raw_text", None)
    (ROOT / "results" / BEDROCK_RESULTS).write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    )


def metrics(label, rows):
    matched = sum(row["expected_fact_match"] for row in rows)
    rejected = sum(row["stop"] == "unsupported_grounding" for row in rows)
    fallback = sum(row["fallback"] for row in rows)
    return f"| {label} | {matched}/{len(rows)} | {rejected}/{len(rows)} | {fallback}/{len(rows)} |"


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
        ("Scripted contract", "m9-assistant-scripted.jsonl"),
        ("Ollama initial schema", "m9-assistant-union.jsonl"),
        ("Ollama separate schemas", "m9-assistant-separated.jsonl"),
        ("Ollama answer guidance", "m9-assistant-final.jsonl"),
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
        "| Run | Expected fact match or safe refusal | Grounding rejections | Total fallbacks |",
        "|---|---:|---:|---:|",
    ]
    for label, file in files:
        lines.append(metrics(label, load_rows(root / "results" / file)))
    bedrock = root / "results" / BEDROCK_RESULTS
    if bedrock.exists():
        rows = load_rows(bedrock)
        validate_bedrock(rows, root)
        arms = {
            label: [row for row in rows if row["model"] == model]
            for model, label in BEDROCK_MODELS.items()
        }
        lines.extend(metrics(label, arm) for label, arm in arms.items())
        lines.extend(
            [
                "",
                "The Bedrock runs reused the final Ollama prompts, schemas and fictional cases. "
                "Bedrock generated JSON from a text prompt through Converse. Ollama used its "
                "structured output API. The results compare the model and transport combinations "
                "on development questions.",
                "",
                "| Bedrock run | Metered calls / attempts | Input tokens | Output tokens | Estimated USD | Median turn | P95 turn |",
                "|---|---:|---:|---:|---:|---:|---:|---:|",
                *[usage_metrics(label, arm) for label, arm in arms.items()],
                "",
                "Costs use returned token usage and the checked-in Stockholm catalog rates. "
                "The Nova Micro rate is an illustrative console rate. Wall time includes planning, "
                "reads and the response. The historical Ollama run did not record timing or token usage. "
                "[AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)",
            ]
        )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze-bedrock", required=True, type=Path)
    freeze(parser.parse_args().freeze_bedrock)


if __name__ == "__main__":
    main()

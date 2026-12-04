"""Render frozen assistant diagnostics without importing application dependencies."""

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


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
        "so they are diagnostic comparisons. Expected facts use specified text markers, not a "
        "human or model judge.",
        "",
        "| Run | Expected fact match or safe refusal | Grounding rejections | Total fallbacks |",
        "|---|---:|---:|---:|",
    ]
    for label, file in files:
        rows = [json.loads(line) for line in (root / "results" / file).read_text().splitlines()]
        matched = sum(row["expected_fact_match"] for row in rows)
        rejected = sum(row["stop"] == "unsupported_grounding" for row in rows)
        fallback = sum(row["fallback"] for row in rows)
        lines.append(
            f"| {label} | {matched}/{len(rows)} | {rejected}/{len(rows)} | {fallback}/{len(rows)} |"
        )
    return "\n".join(lines)

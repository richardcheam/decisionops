"""Select guidance and isotonic confidence groups on development records."""

import argparse
from collections import Counter
import json
from pathlib import Path

from evals.routing.router_data import FOLDER

ROOT = FOLDER.parents[2]
BASELINE = {"invalid": 0.0, "disagree": 0.45, "agree": 0.8}


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def fit(rows):
    groups = []
    output = {"invalid": 0.0}
    for key in ("disagree", "agree"):
        outcomes = [r["predicted"] == r["expected"] for r in rows if r["signal"] == key]
        if outcomes:
            groups.append(([key], sum(outcomes), len(outcomes)))
    if len(groups) == 2 and groups[0][1] / groups[0][2] > groups[1][1] / groups[1][2]:
        groups = [(["disagree", "agree"], sum(v[1] for v in groups), sum(v[2] for v in groups))]
    output.update({key: correct / total for keys, correct, total in groups for key in keys})
    return {"disagree": 0.0, "agree": 0.0, **output}


def predictions(rows, estimates, threshold=None):
    for row in rows:
        kind = row["predicted"]
        confidence = estimates[row["signal"]]
        abstained = threshold is not None and (kind is None or confidence < threshold)
        yield row["expected"], "clarify" if abstained else kind, confidence, abstained


def summary(points):
    points = list(points)
    labels = sorted({truth for truth, *_ in points})
    error = 0.0
    groups = []
    for index in range(5):
        bucket = [p for p in points if min(4, int(p[2] * 5)) == index and not p[3]]
        if bucket:
            accuracy = sum(expected == predicted for expected, predicted, *_ in bucket) / len(
                bucket
            )
            confidence = sum(p[2] for p in bucket) / len(bucket)
            error += len(bucket) * abs(accuracy - confidence)
            groups.append((confidence, accuracy, len(bucket)))
    expected_counts = Counter(p[0] for p in points)
    predicted_counts = Counter(p[1] for p in points)
    true = Counter(p[0] for p in points if p[0] == p[1])
    attempted = sum(not p[3] for p in points)
    return {
        "accuracy": sum(true.values()) / len(points),
        "macro_f1": sum(
            2 * true[label] / (expected_counts[label] + predicted_counts[label]) for label in labels
        )
        / len(labels),
        "ece": error / attempted if attempted else None,
        "coverage": attempted / len(points),
        "groups": groups,
    }


def select(rows):
    if any(row["split"] != "dev" for row in rows):
        raise ValueError("Calibration uses the development split only")
    (model,) = {row["model"] for row in rows}
    roles = {}
    for role in ("customer", "staff"):
        own = [row for row in rows if row["role"] == role and row["corpus"] == "fictional"]
        variants = sorted({row["variant"] for row in own})
        options = []
        for variant in variants:
            items = [row for row in own if row["variant"] == variant]
            estimates = fit(items)
            for threshold in (0.25, 0.45, 0.6, 0.75):
                metrics = summary(predictions(items, estimates, threshold))
                options.append(
                    (
                        metrics["macro_f1"],
                        metrics["accuracy"],
                        metrics["coverage"],
                        -threshold,
                        variant,
                        estimates,
                    )
                )
        _, _, _, negative_threshold, variant, estimates = max(options, key=lambda value: value[:-1])
        roles[role] = {"variant": variant, "estimates": estimates, "threshold": -negative_threshold}
    return {"model": model, "roles": roles}


def evaluate(root=ROOT):
    source = root / "results/routing/m8-router-test.jsonl"
    if not source.exists():
        return []
    chosen = json.loads((root / "data/commerce/router-v1/calibration.json").read_text())
    rows = read(source)
    plots = []
    for corpus, role in (("fictional", "customer"), ("fictional", "staff"), ("abcd", "customer")):
        matching = [r for r in rows if r["corpus"] == corpus and r["role"] == role]
        selected = chosen["roles"][role]
        old = [r for r in matching if r["variant"] == "original"]
        new = [r for r in matching if r["variant"] == selected["variant"]]
        plots.append(
            (
                corpus,
                role,
                len(old),
                summary(predictions(old, BASELINE)),
                summary(predictions(new, selected["estimates"], selected["threshold"])),
            )
        )
    return plots


def chart(root=ROOT):
    plots = evaluate(root)
    if not plots:
        return None
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="840" height="300" viewBox="0 0 840 300" role="img" aria-labelledby="title">',
        '<title id="title">Intent confidence versus observed accuracy</title><rect width="840" height="300" fill="white"/>',
        '<text x="20" y="24" font-size="15" font-family="sans-serif">Observed accuracy vs confidence (grey: original, blue: calibrated)</text>',
    ]
    for index, (corpus, role, _, old, new) in enumerate(plots):
        left = 40 + 280 * index
        name = f"{corpus.upper() if corpus == 'abcd' else 'Fictional'} {role}"
        svg.append(f'<text x="{left}" y="48" font-size="14" font-family="sans-serif">{name}</text>')
        svg.append(
            f'<path d="M{left} 62V242H{left + 180}M{left} 242L{left + 180} 62" fill="none" stroke="#a1a1aa"/>'
        )
        for measures, color in ((old, "#52525b"), (new, "#2563eb")):
            for confidence, accuracy, count in measures["groups"]:
                svg.append(
                    f'<circle cx="{left + confidence * 180}" cy="{242 - accuracy * 180}" r="5" fill="{color}"><title>{count} cases</title></circle>'
                )
        svg.append(
            f'<text x="{left}" y="267" font-size="12" font-family="sans-serif">0% confidence</text><text x="{left + 140}" y="267" font-size="12" font-family="sans-serif">100%</text>'
        )
    return "\n".join(svg + ["</svg>", ""])


def render(root=ROOT):
    plots = evaluate(root)
    if not plots:
        return ""
    lines = [
        "## Intent routing and clarification",
        "",
        "The existing typed router and the tuned router use the same local model. "
        "Three prompt variants competed on development messages only. The development fit "
        "estimates correctness for model/rule agreement bins with a monotonic constraint. "
        "Low confidence asks for clarification and cannot authorize a case action. ECE is the "
        "expected calibration error over admitted predictions using five fixed bins. "
        "The baseline uses predefined confidence estimates because its model emits an intent without a probability.",
        "",
        "![Reliability diagrams by dataset and role](assets/router-reliability.svg)",
        "",
        "| Dataset | Role | Turns | Accuracy before → after | Macro-F1 before → after | ECE before → after | Coverage after |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]

    def fmt(first, second, key):
        return " → ".join(
            "—" if item is None else f"{item:.1%}" for item in (first[key], second[key])
        )

    for corpus, role, count, before, after in plots:
        lines.append(
            f"| {corpus} | {role} | {count} | {fmt(before, after, 'accuracy')} | "
            f"{fmt(before, after, 'macro_f1')} | {fmt(before, after, 'ece')} | {after['coverage']:.1%} |"
        )
    lines += [
        "",
        "The fictional customer set improved, while the staff set lost accuracy and macro-F1. "
        "ABCD accuracy improved but the router was overconfident on human-written requests. "
        "Deployment keeps this profile opt-in per role. "
        "[Routing configuration](development.md#router-calibration)",
        "",
        "Fictional examples use separately phrased test families with several formatting variants per family. "
        "The ABCD subset uses delexicalized opening requests from the original test split, stratified by mapped "
        "intent. ABCD labels derive from scenario metadata, which can include details absent from the first request. "
        "The results describe a human-written role-play dataset. [ABCD paper](https://aclanthology.org/2021.naacl-main.239/)",
        "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.write_text(json.dumps(select(read(args.dev)), indent=2) + "\n")


if __name__ == "__main__":
    main()

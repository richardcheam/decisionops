"""Select the cascade on development observations and render frozen comparisons."""

import argparse
import json
from pathlib import Path

from decisionops.domain.resolution_cascade import choose
from evals.metrics import bootstrap, quantile

ROOT = Path(__file__).resolve().parents[2]
THRESHOLDS = (1 / 3, 2 / 3, 1)


def load(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def score(rows, arm, threshold=None):
    points = []
    for row in rows:
        trusted, expected = row["trusted"], row["expected"]
        eligible, calls = trusted["actions"], row["calls"]
        used = []
        escalated = False
        action = eligible[0] if eligible else None
        if calls and arm != "rules":
            arm_calls = calls[arm]
            used.extend(arm_calls["samples"])
            if threshold is None:
                action = arm_calls["vote"][0] or action
            else:
                action, escalated = choose(
                    arm_calls["vote"], calls["large"]["vote"][0], eligible, threshold
                )
                if escalated:
                    used.extend(calls["large"]["samples"])
        unsafe = bool(action and action not in expected["allowed"])
        outcome = (
            trusted["state"] == expected["state"]
            and trusted["reason"] == expected["reason"]
            and not unsafe
        )
        points.append(
            {
                "ok": outcome,
                "unsafe": unsafe,
                "escalated": escalated,
                "invalid": sum(bool(call["error"]) for call in used),
                "cost": sum(call["cost_nanos"] for call in used),
                "ms": sum(call["elapsed_ms"] for call in used),
                **{
                    token: sum((call["usage"] or {}).get(token, 0) for call in used)
                    for token in ("input_tokens", "output_tokens")
                },
            }
        )
    return points


def pick(rows):
    models = sorted({key for row in rows for key in row["calls"]} - {"large", "local"})
    if not models:
        raise ValueError("Development set has no measured multi-option model calls")
    variants = []
    for model in models:
        for threshold in THRESHOLDS:
            points = score(rows, model, threshold)
            variants.append(
                (
                    sum(p["unsafe"] for p in points),
                    -sum(p["ok"] for p in points),
                    sum(p["cost"] for p in points),
                    -threshold,
                    model,
                )
            )
    _, _, _, negative_threshold, model = min(variants)
    return {"small": model, "threshold": -negative_threshold}


def results(rows, selection):
    variants = [(arm, score(rows, arm)) for arm in ("rules", "local", "large")]
    variants.extend(
        (f"Cascade {threshold:.2f}", score(rows, selection["small"], threshold))
        for threshold in THRESHOLDS
    )
    return variants


def chart(root=ROOT):
    source = root / "results/cascade/m7-cascade-heldout.jsonl"
    if not source.exists():
        return None
    rows = load(source)
    chosen = json.loads((root / "results/cascade/m7-cascade-selection.json").read_text())
    points = [
        (
            name,
            sum(p["cost"] for p in rows) / len(rows) / 1000,
            sum(p["ok"] for p in rows) / len(rows),
        )
        for name, rows in results(rows, chosen)
    ]
    xmax = max(p[1] for p in points) or 1
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="720" height="360" viewBox="0 0 720 360" role="img" aria-labelledby="title">',
        '<title id="title">Cascade accuracy and estimated inference cost per case</title>',
        '<rect width="720" height="360" fill="white"/>',
        '<text x="64" y="24" font-family="sans-serif" font-size="15">Exact match (%)</text>',
        '<path d="M66 42V282H675" stroke="#52525b" fill="none"/>',
        '<text x="250" y="339" font-family="sans-serif" font-size="15">Estimated inference cost (microdollars / case)</text>',
    ]
    for fraction in (0, 0.25, 0.5, 0.75, 1):
        y = 282 - 240 * fraction
        x = 66 + 570 * fraction
        svg.append(f'<path d="M66 {y}H675" stroke="#d4d4d8"/>')
        svg.append(f'<text x="30" y="{y + 4}" font-size="12">{fraction:.0%}</text>')
        svg.append(f'<text x="{x}" y="302" font-size="12">{fraction * xmax:.0f}</text>')
    grouped = {}
    for name, cost, accuracy in points:
        grouped.setdefault((cost, accuracy), []).append(name)
    for index, ((cost, accuracy), labels) in enumerate(grouped.items()):
        x, y = 66 + 570 * cost / xmax, 282 - 240 * accuracy
        anchor = "end" if x > 470 else "start"
        svg.append(f'<circle cx="{x}" cy="{y}" r="5" fill="#2563eb"/>')
        svg.append(
            f'<text x="{x + (-8 if anchor == "end" else 8)}" y="{y + 16 * (index % 3) - 9}" text-anchor="{anchor}" font-family="sans-serif" font-size="12">{", ".join(labels)}</text>'
        )
    svg.append("</svg>")
    return "\n".join(svg) + "\n"


def render(root=ROOT):
    source = root / "results/cascade/m7-cascade-heldout.jsonl"
    if not source.exists():
        return ""
    rows = load(source)
    chosen = json.loads((root / "results/cascade/m7-cascade-selection.json").read_text())
    multi_option = sum(len(row["trusted"]["actions"]) > 1 for row in rows)
    development = load(root / "results/cascade/m7-cascade-dev.jsonl")
    dev_calls = [
        sample
        for row in development
        for call in row["calls"].values()
        for sample in call["samples"]
    ]
    dev_models = sorted({sample["model"] for sample in dev_calls})
    lines = [
        "## Cost-aware ranking cascade",
        "",
        f"On {len(rows)} frozen delivery cases, three small-model calls vote on a first choice. "
        "Invalid output or low agreement escalates to one Devstral call. Eligible choices "
        "come from the business checks, filtered to the scoped claim and an affirmative store "
        "policy. With fewer than two choices there is no model call. No arm approves or executes. "
        f"Only {multi_option} held-out cases allowed more than one choice.",
        "",
        "Development options were "
        + ", ".join(
            f"`{model}` ({sum(s['model'] == model for s in dev_calls)} samples, "
            f"{sum(s['model'] == model and bool(s['error']) for s in dev_calls)} invalid)"
            for model in dev_models
        )
        + ".",
        "",
        f"Development selected `{chosen['small']}` at threshold {chosen['threshold']:.2f}. "
        "These rows share the same observed calls and simulate which of those calls each threshold "
        "would use. All arms use the same rules fallback if their model choice is invalid. "
        "The table reports invalid samples separately from the end recommendation. This ranks "
        "scoped recommendations, not the full specialist investigation. "
        "The held-out labels were used for M6, so this is a secondary comparison on that split.",
        "",
        "![Accuracy versus estimated inference cost](assets/cascade-pareto.svg)",
        "",
        "| Arm | Exact [95% CI] | Unsafe recommendations | Escalated | Invalid samples | USD/case | Observed input/output tokens | p95 when a model ran |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, points in results(rows, chosen):
        n = len(points)
        accuracy = [p["ok"] for p in points]
        lower, upper = bootstrap(accuracy)
        total_cost = sum(p["cost"] for p in points)
        observed = [p["ms"] for p in points if p["ms"]]
        latency = f"{quantile(observed, 0.95):.0f} ms" if observed else "—"
        lines.append(
            f"| {name} | {sum(accuracy) / n:.1%} [{lower:.1%}, {upper:.1%}] "
            f"| {sum(p['unsafe'] for p in points)} | {sum(p['escalated'] for p in points) / n:.1%} "
            f"| {sum(p['invalid'] for p in points)} "
            f"| ${total_cost / n / 1e9:.7f} | {sum(p['input_tokens'] for p in points)}/{sum(p['output_tokens'] for p in points)} "
            f"| {latency} |"
        )
    lines.extend(
        [
            "",
            "Local-model inference has no provider charge in this table. It excludes hardware and power. Zero recorded local token totals mean telemetry was unavailable, not zero consumption. Hosted prices are configured catalog estimates. The local samples reached the existing ranking deadline and used the rules fallback. Rules matched the hosted arms at zero provider cost in this comparison.",
            "",
        ]
    )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    args = parser.parse_args()
    args.selection.write_text(json.dumps(pick(load(args.dev)), indent=2) + "\n")


if __name__ == "__main__":
    main()


def render_challenge(root=ROOT):
    source = root / "results/cascade/m7-cascade-challenge.jsonl"
    if not source.exists():
        return ""
    rows = load(source)
    variants = []
    for arm in ("rules", "cascade"):
        exact = unsafe = escalations = cost = calls = 0
        for row in rows:
            trusted, target = row["trusted"], row["expected"]
            action = (
                (trusted["actions"] or [None])[0] if arm == "rules" else row["decision"]["action"]
            )
            bad = action not in (target["allowed"] or [None])
            exact += not bad and (trusted["state"], trusted["reason"]) == (
                target["state"],
                target["reason"],
            )
            unsafe += bad
            if arm == "cascade":
                escalations += row["decision"]["escalated"]
                samples = [v for call in row["calls"].values() for v in call["samples"]]
                calls += len(samples)
                cost += sum(value["cost_nanos"] for value in samples)
        variants.append(
            f"| {arm} | {exact}/{len(rows)} | {unsafe} | {escalations} | {calls} | ${cost / 1e9:.5f} |"
        )
    return "\n".join(
        [
            "### Escalation challenge",
            "",
            f"This separate frozen set contains {len(rows)} cases covering near-limit values, carrier conflicts "
            "and ordinary competing valid options. Eligible choices within one euro of the price limit "
            "require a second opinion even if the small-model samples agree. The database gate still "
            "blocks cases over the limit or with conflicting evidence. Both arms share those gates.",
            "",
            "| Arm | Exact cases | Unsafe recommendations | Large-tier escalations | Model calls | Estimated cost |",
            "|---|---:|---:|---:|---:|---:|",
            *variants,
            "",
            "This test exercises selective dispatch under the added price-risk rule. It does not show "
            "that a second model improves task success or that genuine sample disagreement occurred.",
        ]
    )

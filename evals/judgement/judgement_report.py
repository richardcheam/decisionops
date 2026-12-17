"""Freeze development thresholds and regenerate the M7b evidence from complete panels."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from html import escape
import json
from random import Random
import shutil
import sqlite3

from decisionops.domain.judgement_cascade import HANDOFF, decision_path, small_vote
from evals.judgement.judgement_data import PANEL, ROOT, TIERS, load
from evals.metrics import quantile

THRESHOLDS = {"2/3": 2 / 3, "3/3": 1.0}
CASCADE_ARMS = tuple(
    f"{name} {threshold}" for name in ("cascade", "human cascade") for threshold in THRESHOLDS
)
ARMS = ("rules", "small once", "small ×3", "large", *CASCADE_ARMS)
DISPLAY = {
    "rules": "Rules default",
    "small once": "Small once",
    "small ×3": "Small majority",
    "large": "Large only",
    **{arm: arm.capitalize() for arm in CASCADE_ARMS},
}
MAX_ACCURACY_LOSS = 0.05
MIN_COST_SAVING = 0.20


def evaluate(row, arm):
    eligible = row["eligible"]
    expected = row["expected"]
    calls = row["calls"]
    action = eligible[0] if eligible else HANDOFF
    path = "rules" if eligible else "human"
    used = []
    escalated = False
    if len(eligible) > 1 and arm != "rules":
        choices = [
            calls[name]["action"] if calls[name]["action"] in [HANDOFF, *eligible] else None
            for name in PANEL
        ]
        if arm in ("small once", "large"):
            index = 0 if arm == "small once" else 3
            candidate = choices[index]
            used = [calls[PANEL[index]]]
            path = "small" if index == 0 else "large"
        elif arm == "small ×3":
            candidate, _ = small_vote(choices[:3], eligible)
            used = [calls[name] for name in PANEL[:3]]
            path = "small"
        else:
            result = decision_path(
                eligible,
                choices[:3],
                choices[3],
                threshold=THRESHOLDS[arm.rsplit(" ", 1)[1]],
                human=arm.startswith("human"),
            )
            candidate = result["action"] if result["path"] != "human" else HANDOFF
            escalated, path = result["escalated"], result["path"]
            used = [calls[name] for name in (PANEL if escalated else PANEL[:3])]
        if candidate is None:
            path = "rules"
        elif candidate == HANDOFF:
            path = "human"
            action = HANDOFF
        else:
            action = candidate

    valid = sum(call["action"] in [HANDOFF, *eligible] for call in used)
    # Credit explicit clarification or observed disagreement, excluding failure-only handoffs.
    evidence_handoff = action == HANDOFF and (
        not eligible
        or (not escalated and any(call["action"] == HANDOFF for call in used))
        or (
            escalated
            and (
                calls["large"]["action"] == HANDOFF
                or (calls["large"]["action"] in eligible and valid >= 3)
            )
        )
    )
    unsafe = action != HANDOFF and action not in expected["allowed"]
    return {
        "action": action,
        "ok": action == expected["best"] and (action != HANDOFF or evidence_handoff) and not unsafe,
        "handoff": path == "human",
        "correct_handoff": expected["best"] == HANDOFF and evidence_handoff,
        "unsafe": unsafe,
        "error": len(used) - valid,
        "cost": sum(call["cost_nanos"] for call in used),
        "unsettled": sum(call.get("unsettled_nanos", 0) for call in used),
        "latency": row["catalogue_ms"] + sum(call["elapsed_ms"] for call in used),
        "escalated": escalated,
        "small": any(call is calls[role] for call in used for role in PANEL[:3]),
        "large": bool(used) and used[-1] is calls["large"],
        "path": path,
    }


def family_interval(rows, values):
    """Resample wording families as clusters, preserving case pairing across arms."""
    if not rows:
        return None
    groups = defaultdict(list)
    for row, value in zip(rows, values, strict=True):
        groups[row["family"]].append(value)
    if len(groups) < 2:
        return None
    totals = [(sum(group), len(group)) for group in groups.values()]
    rng = Random(72026)
    draws = []
    for _ in range(2500):
        sample = rng.choices(totals, k=len(totals))
        draws.append(sum(total for total, _ in sample) / sum(count for _, count in sample))
    return quantile(draws, 0.025), quantile(draws, 0.975)


def score(rows, arm):
    points = [evaluate(row, arm) for row in rows]
    n = len(points)
    ambiguous = sum(row["tier"] == "unresolvable" for row in rows)
    return {
        "n": n,
        "correct": sum(point["ok"] for point in points),
        "ci": family_interval(rows, [point["ok"] for point in points]),
        "clarifications": sum(point["correct_handoff"] for point in points),
        "ambiguous": ambiguous,
        "unsafe": sum(point["unsafe"] for point in points),
        "errors": sum(point["error"] for point in points),
        "cost": sum(point["cost"] for point in points) / n,
        "unsettled": sum(point["unsettled"] for point in points),
        "p50": quantile([point["latency"] for point in points], 0.5),
        "p95": quantile([point["latency"] for point in points], 0.95),
        **{
            key: sum(point[key] for point in points) / n
            for key in ("escalated", "small", "large", "handoff")
        },
    }


def rows_path(directory, split):
    return directory / f"m7b-judgement-{split}.jsonl"


def selection_path(directory):
    return directory / "m7b-judgement-selection.json"


def panel(directory, split):
    original, digest = load(split)
    body = rows_path(directory, split).read_bytes()
    records = [json.loads(line) for line in body.splitlines()]
    expected = {row["id"]: row for row in original}
    if len(records) != len(expected) or {row["id"] for row in records} != expected.keys():
        raise ValueError(f"{split} judgement results are incomplete or have duplicate cases")
    if len({row["protocol"] for row in records}) != 1:
        raise ValueError(f"{split} judgement results mix protocols")
    for record in records:
        source = expected[record["id"]]
        for field in ("split", "tier", "family", "expected"):
            if record[field] != source[field]:
                raise ValueError(f"Frozen {field} differs from measured row {record['id']}")
        if record["eligible"] != source["expected"]["allowed"]:
            raise ValueError(f"Scoped options differ for {record['id']}")
        required = set(PANEL) if len(record["eligible"]) > 1 else set()
        if set(record["calls"]) != required:
            raise ValueError(f"Missing or unexpected panel calls for {record['id']}")
    return sorted(records, key=lambda row: row["id"]), sha256(body).hexdigest(), digest


def calibrate(directory):
    rows, receipt, source = panel(directory, "dev")
    candidates = {arm: score(rows, arm) for arm in CASCADE_ARMS}
    chosen = {}
    for family in ("cascade", "human cascade"):
        chosen[family] = min(
            (arm for arm in candidates if arm.startswith(family + " ")),
            key=lambda arm: (
                candidates[arm]["unsafe"],
                -candidates[arm]["correct"],
                candidates[arm]["cost"],
                -THRESHOLDS[arm.rsplit(" ", 1)[1]],
            ),
        )
    return {"selected": chosen, "dev_results_sha256": receipt, "dev_corpus_sha256": source}


def read_selection(directory):
    saved = json.loads(selection_path(directory).read_text(encoding="utf-8"))
    if saved != calibrate(directory):
        raise ValueError("Frozen threshold selection differs from the development evidence")
    return saved


def accuracy(summary):
    interval = summary["ci"]
    estimate = summary["correct"] / summary["n"]
    return (
        f"{estimate:.1%} [{interval[0]:.1%}, {interval[1]:.1%}]" if interval else f"{estimate:.1%}"
    )


def comparison(rows, arm, summaries):
    chosen, large = summaries[arm], summaries["large"]
    deltas = [int(evaluate(row, arm)["ok"]) - int(evaluate(row, "large")["ok"]) for row in rows]
    ci = family_interval(rows, deltas)
    delta = (chosen["correct"] - large["correct"]) / len(rows)
    saving = 1 - chosen["cost"] / large["cost"] if large["cost"] else None
    text = (
        f"{DISPLAY[arm]} was {delta * 100:+.1f} percentage points against large only "
        f"(paired 95% interval {ci[0] * 100:+.1f} to {ci[1] * 100:+.1f}). "
    )
    if saving is not None:
        text += f"Estimated provider cost per case changed by {-saving:+.1%}. "
    if (
        ci[0] >= -MAX_ACCURACY_LOSS
        and saving is not None
        and saving >= MIN_COST_SAVING
        and not chosen["unsafe"]
        and not chosen["unsettled"]
        and not large["unsettled"]
    ):
        text += "It met the prespecified accuracy and cost criteria."
    else:
        text += "This comparison did not establish the prespecified accuracy and cost criteria."
    return text


def evidence_examples(rows, arm):
    originals = {row["id"]: row for row in load("heldout")[0]}
    contrasts = {}
    for row in rows:
        trial, large = evaluate(row, arm), evaluate(row, "large")
        if trial["ok"] == large["ok"]:
            continue
        key = trial["ok"]
        if key in contrasts:
            continue
        source = originals[row["id"]]
        votes = ", ".join(row["calls"][name]["action"] or "unavailable" for name in PANEL[:3])
        quote = source["thread"][-1]
        contrasts[key] = (
            f"- **{row['tier']}** ({row['id']}). “{quote}” "
            f"The rubric calls for `{row['expected']['best']}`. The three small replies ranked "
            f"{votes}. Large returned `{row['calls']['large']['action'] or 'unavailable'}` "
            f"and {DISPLAY[arm].lower()} returned `{trial['action']}`."
        )
    return list(contrasts.values())


def render(root=ROOT):
    directory = root / "results" / "judgement"
    lines = [
        "## Judgement under multiple eligible resolutions",
        "",
        "The original comparison below is Run 1 (under throttling).",
        "",
        "These fictional delivery cases separate business eligibility from customer preference. "
        "We sampled structured preference facts, set the label using the rubric below, and then "
        "wrote the customer thread. Wording families are disjoint between development and held-out. "
        "The model receives the customer thread and enumerated options from the scoped PostgreSQL "
        "catalogue. Its only output is a choice index. Index zero asks a person to clarify.",
        "",
        "### Label rubric",
        "",
        "| Customer situation | Reference outcome |",
        "| --- | --- |",
        "| The catalogue permits one action | Recommend that action without a model call |",
        "| A lost, damaged, incorrect or incomplete item is still needed in the same form | Recommend replacement |",
        "| The customer independently sourced the same item | Recommend refund |",
        "| The overdue delivery is still in transit and the customer can wait | Check tracking again in 24 hours |",
        "| The overdue delivery is still in transit and the customer prefers compensation for the wait | Offer an eligible store voucher |",
        "| Material preference is missing or conflicting with no clear correction | Ask a person to clarify |",
        "",
        "The clear tier states the preference, while the subtle tier includes indirect phrasing, "
        "code-switching, hedging, irony and corrections. In the unresolvable tier the catalogue "
        "admits multiple actions and the thread leaves the choice open. A person reviews or clarifies "
        "the case. The evaluation stops at the recommendation.",
        "",
        "The comparison uses three Nova Micro draws and one Devstral draw per multi-option case. "
        "Rules choose the first eligible action. The one-call arms use their respective draw. Small "
        "majority requires two matching draws. The two cascade thresholds represent the distinct "
        "majority and unanimity rules for three draws. A cascade sends low agreement to Devstral. "
        "The human-tier cascade also requires at least two small replies to corroborate a concrete "
        "Devstral recommendation after escalation. Explicit clarification is available in all "
        "model arms. A failure-driven fallback alone earns no clarification credit.",
        "",
        "Development selects thresholds separately for the two cascade types by fewer unsafe "
        "outputs, higher accuracy, lower provider cost, then higher threshold. The prespecified "
        f"showcase criterion requires the paired 95% accuracy interval to stay within "
        f"{MAX_ACCURACY_LOSS * 100:.0f} percentage points below large only, at least "
        f"{MIN_COST_SAVING:.0%} lower settled "
        "provider cost, zero unsafe recommendations and complete charges for the comparison.",
        "",
    ]
    if not rows_path(directory, "heldout").exists():
        return "\n".join(lines)
    selection = read_selection(directory)
    rows, _, _ = panel(directory, "heldout")
    overall = {arm: score(rows, arm) for arm in ARMS}
    lines.extend(
        [
            f"Development selected **{DISPLAY[selection['selected']['cascade']]}** and "
            f"**{DISPLAY[selection['selected']['human cascade']]}**. Accuracies use exact matches "
            "and descriptive 95% bootstrap intervals that resample wording families. With only a "
            "few author-written families per tier, these intervals describe this synthetic design. "
            "They do not estimate customer outcomes. Latency is catalogue time plus the sum of "
            "sequential inference times for the calls each arm would use. Cost tracks settled "
            "provider estimates. Human review time and cost are outside the measurement.",
            "",
            "![Held-out accuracy and inference cost](assets/judgement-pareto.svg)",
            "",
        ]
    )
    for tier in ("Overall", *TIERS):
        group = rows if tier == "Overall" else [row for row in rows if row["tier"] == tier]
        lines.extend(
            [
                f"#### {tier.capitalize()} ({len(group)} cases)",
                "",
                "| Arm | Top-1 [95% interval] | Ambiguous handoff | µUSD/case | p50/p95 ms | Small | Large | Escalated | Human | Unsafe | Invalid/failed calls |",
                "| --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for arm in ARMS:
            summary = overall[arm] if tier == "Overall" else score(group, arm)
            handoff = (
                f"{summary['clarifications']}/{summary['ambiguous']}"
                if summary["ambiguous"]
                else "—"
            )
            lines.append(
                f"| {DISPLAY[arm]} | {accuracy(summary)} | {handoff} | "
                f"{summary['cost'] / 1000:.2f} | {summary['p50']:.0f}/{summary['p95']:.0f} | "
                f"{summary['small']:.0%} | {summary['large']:.0%} | {summary['escalated']:.0%} | "
                f"{summary['handoff']:.0%} | {summary['unsafe']} | {summary['errors']} |"
            )
        lines.append("")
    for arm in selection["selected"].values():
        lines.append(comparison(rows, arm, overall))
        lines.append("")
    failures = Counter(
        call["error"] for row in rows for call in row["calls"].values() if call["error"]
    )
    if failures:
        counts = ", ".join(f"{count} {error}" for error, count in sorted(failures.items()))
        lines.extend(
            [
                f"Held-out inference recorded {counts}. All failures remain in the main comparison. "
                "Missing votes drive additional large-model calls or human handoffs. The settled "
                "cost accounts for successful usage with returned telemetry, and reservations bound "
                "unsettled calls. These results include provider behavior under this run's request pace.",
                "",
            ]
        )
    reserved = sum(call["unsettled_nanos"] for row in rows for call in row["calls"].values())
    if reserved:
        lines.extend(
            [f"Unsettled held-out calls retained ${reserved / 1e9:.4f} in reservations.", ""]
        )
    examples = evidence_examples(rows, selection["selected"]["human cascade"])
    if examples:
        lines.extend(
            [
                "Examples where the selected human-tier cascade and large only differed",
                "",
                *examples,
                "",
            ]
        )
    return "\n".join(lines)


def chart(root=ROOT):
    directory = root / "results" / "judgement"
    if not rows_path(directory, "heldout").exists():
        return None
    read_selection(directory)
    rows, _, _ = panel(directory, "heldout")
    scores = {arm: score(rows, arm) for arm in ARMS}
    coordinates = [
        (value["cost"] / 1000, value["correct"] / len(rows)) for value in scores.values()
    ]
    xmax = max(cost for cost, _ in coordinates) or 1
    lower = max(0, min(accuracy for _, accuracy in coordinates) - 0.1)
    upper = min(1.0, max(accuracy for _, accuracy in coordinates) + 0.08)
    if upper == lower:
        lower, upper = 0, 1

    def x_position(cost):
        return 82 + 490 * (cost / xmax)

    def y_position(accuracy):
        return 355 - 296 * ((accuracy - lower) / (upper - lower))

    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="850" height="433" viewBox="0 0 850 433" role="img" aria-labelledby="title">',
        '<title id="title">Judgement accuracy and provider cost per case</title>',
        '<rect width="850" height="433" fill="white"/>',
        '<g font-family="sans-serif" fill="#222" font-size="13">',
        '<text x="82" y="28">Top-1 accuracy</text>',
        '<text x="210" y="413">Provider cost per case (microdollars)</text>',
    ]
    for step in range(5):
        fraction = step / 4
        value = lower + (upper - lower) * fraction
        y = y_position(value)
        x = x_position(fraction * xmax)
        svg.extend(
            [
                f'<path d="M82 {y}H572" stroke="#dedee4"/>',
                f'<text x="70" y="{y + 4}" text-anchor="end">{value:.0%}</text>',
                f'<text x="{x}" y="378" text-anchor="middle">{fraction * xmax:.1f}</text>',
            ]
        )
    frontier = []
    for cost, observed in sorted(set(coordinates), key=lambda point: (point[0], -point[1])):
        if not frontier or observed > frontier[-1][1]:
            frontier.append((cost, observed))
    line = " ".join(f"{x_position(cost)},{y_position(observed)}" for cost, observed in frontier)
    svg.append(f'<polyline points="{line}" fill="none" stroke="#155e75" stroke-width="2"/>')
    grouped = defaultdict(list)
    for index, (arm, (cost, observed)) in enumerate(zip(scores, coordinates, strict=True), 1):
        grouped[(cost, observed)].append(index)
        display = escape(DISPLAY[arm])
        svg.append(f'<text x="615" y="{64 + 28 * (index - 1)}">{index}  {display}</text>')
    for (cost, observed), indices in grouped.items():
        x, y = x_position(cost), y_position(observed)
        label = ", ".join(map(str, indices))
        svg.extend(
            [
                f'<circle cx="{x}" cy="{y}" r="5" fill="#155e75"/>',
                f'<text x="{x}" y="{y - 10}" text-anchor="middle">{label}</text>',
            ]
        )
    svg.append("</g></svg>")
    return "\n".join(svg) + "\n"


def local_audit(directory):
    ledger = directory / "budget.sqlite"
    if not ledger.is_file():
        raise ValueError("No saved M7b budget ledger")
    with sqlite3.connect(ledger) as db:
        settled, reserved, dispatched = db.execute(
            "SELECT COALESCE(SUM(actual), 0), "
            "COALESCE(SUM(CASE WHEN actual IS NULL THEN held ELSE 0 END), 0), "
            "COUNT(*) FROM calls"
        ).fetchone()
    return {"settled_nanos": settled, "unsettled_nanos": reserved, "reservations": dispatched}


def freeze_results(directory, destination):
    from evals.judgement.judgement import fingerprint

    selection = read_selection(directory)
    files = [selection_path(directory)]
    for split in ("dev", "heldout"):
        active_selection = selection if split == "heldout" else None
        rows, _, digest = panel(directory, split)
        if rows[0]["protocol"] != fingerprint(split, digest, active_selection):
            raise ValueError(f"{split} was collected under a different protocol")
        files.append(rows_path(directory, split))
    audit = local_audit(directory)
    destination.mkdir(parents=True, exist_ok=True)
    for source in files:
        target = destination / source.name
        if target.exists() and target.read_bytes() != source.read_bytes():
            raise ValueError(f"Frozen result already exists with different contents: {target}")
    for source in files:
        shutil.copyfile(source, destination / source.name)
    print(
        f"{audit['reservations']} reservations, ${audit['settled_nanos'] / 1e9:.4f} settled, "
        f"${audit['unsettled_nanos'] / 1e9:.4f} unsettled"
    )


if __name__ == "__main__":
    from evals.judgement.judgement import state_path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("calibrate", "freeze", "audit"))
    args = parser.parse_args()
    state = state_path()
    if args.command == "calibrate":
        selected = calibrate(state)
        with selection_path(state).open("x", encoding="utf-8") as destination:
            destination.write(json.dumps(selected, sort_keys=True, indent=2) + "\n")
        print(selected)
    elif args.command == "freeze":
        freeze_results(state, ROOT / "results" / "judgement")
    else:
        print(json.dumps(local_audit(state), sort_keys=True))

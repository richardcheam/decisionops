"""Summarize frozen retail trials without importing tau2 or making provider calls."""

import argparse
from collections import Counter, defaultdict
from math import comb
import json
from pathlib import Path
import tomllib

from evals.metrics import bootstrap, quantile

ROOT = Path(__file__).resolve().parents[2]
ARMS = ("baseline", "scaffold")


def public_rows(rows):
    for row in rows:
        yield {
            **{
                key: row[key]
                for key in (
                    "id",
                    "trial",
                    "arm",
                    "phase",
                    "evaluation",
                    "category",
                    "reward",
                    "termination",
                    "protocol",
                    "seed",
                )
            },
            "elapsed_ms": row["elapsed_ms"],
            "calls": row["calls"],
            **(
                {
                    "writes": [
                        {key: call[key] for key in ("tool", "reasons", "executed")}
                        for call in row["writes"]
                    ],
                    "original_replay_reward": row.get("original_replay_reward"),
                }
                if "writes" in row
                else {}
            ),
        }


def settled_nanos(row):
    return sum(
        sum(call["cost_nanos"].values()) for call in row["calls"] if call["cost_nanos"] is not None
    )


def estimate(rows, full_simulations):
    have_usage = any(call["cost_nanos"] is not None for row in rows for call in row["calls"])
    return (
        sum(map(settled_nanos, rows)) / 1e9 / len(rows) * full_simulations
        if rows and have_usage
        else None
    )


def pass_rates(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["id"]].append(row["reward"] == 1)
    output = []
    for k in range(1, 5):
        cases = [
            comb(sum(values), k) / comb(len(values), k)
            for values in grouped.values()
            if len(values) >= k
        ]
        if cases:
            output.append((sum(cases) / len(cases), bootstrap(cases)))
        else:
            output.append(None)
    return output


def arms_by_category(rows):
    values = defaultdict(list)
    for row in rows:
        for category in row["category"] or ["information"]:
            values[category, row["arm"]].append(row["reward"] == 1)
    return values


def arm_delta(rows):
    samples = defaultdict(dict)
    for row in rows:
        samples[row["id"], row["trial"]][row["arm"]] = row["reward"] == 1
    cases = defaultdict(list)
    for (case_id, _), pair in samples.items():
        if all(arm in pair for arm in ARMS):
            cases[case_id].append(int(pair["scaffold"]) - int(pair["baseline"]))
    changes = [sum(group) / len(group) for group in cases.values()]
    return (sum(changes) / len(changes), bootstrap(changes)) if changes else None


def render(root=ROOT):
    probe_path = root / "results/m6b-retail-probe.jsonl"
    if not probe_path.exists():
        return ""
    rows = [json.loads(line) for line in probe_path.read_text().splitlines()]
    probe_info = json.loads((root / "results/m6b-retail-protocol.json").read_text())
    protocol = tomllib.loads((root / "evals/tau2/protocol.toml").read_text())
    planned = probe_info["full_simulations"]
    held = estimate(rows, planned)
    lines = [
        "## External retail benchmark",
        "",
        "### Superseded adapter v1",
        "",
        f"The pinned retail base split from τ-bench {protocol['tag']} contains {probe_info['base_tasks']} tasks. "
        f"The paired cost probe drew {len({row['id'] for row in rows})} of them with seed {protocol['seed']} "
        "and one trial for each arm. Both used the same agent model and user simulator.",
        "The transport pilot used the first two sampled tasks, which were repeated in the cost probe. "
        "No scaffold behavior was tuned after the pilot.",
        "",
        f"- Agent: `{probe_info['model']}` at temperature {protocol['agent_temperature']}.",
        f"- User simulator: `{probe_info['user_model']}` at temperature {protocol['user_temperature']}.",
        "- Baseline: upstream tool-calling agent. Scaffold: ownership, status, item scope, and exact confirmation gates.",
        "- Both arms share the provider output cap and budget meter. The probe uses upstream database replay scoring.",
        "",
        "These are database-only probe results. Official scoring also evaluates natural-language assertions "
        "where the task calls for them. The full official run remains pending.",
        "",
        "| Arm | Trials | Database Pass¹ [95% CI] | Pass² | Pass³ | Pass⁴ | Median / p95 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in ARMS:
        sample = [row for row in rows if row["arm"] == arm]
        formatted = [
            "—" if value is None else f"{value[0]:.1%} [{value[1][0]:.1%}, {value[1][1]:.1%}]"
            for value in pass_rates(sample)
        ]
        elapsed = [row["elapsed_ms"] / 1000 for row in sample]
        timing = (
            f"{quantile(elapsed, 0.5):.1f} / {quantile(elapsed, 0.95):.1f} s" if sample else "—"
        )
        lines.append(f"| {arm} | {len(sample)} | " + " | ".join(formatted) + f" | {timing} |")
    delta = arm_delta(rows)
    if delta:
        lines += [
            "",
            f"Paired difference (scaffold minus baseline) {delta[0] * 100:+.1f} percentage points "
            f"[{delta[1][0] * 100:+.1f}, {delta[1][1] * 100:+.1f}]. "
            "Bootstrap resampling keeps both arms for each task together.",
        ]
    by_category = arms_by_category(rows)
    lines += [
        "",
        "| Expected action category | Baseline passed | Scaffold passed |",
        "|---|---:|---:|",
    ]
    for category in sorted({key[0] for key in by_category}):
        values = [by_category[category, arm] for arm in ARMS]
        lines.append(
            f"| {category.replace('_', ' ')} | {sum(values[0])}/{len(values[0])} | "
            f"{sum(values[1])}/{len(values[1])} |"
        )
    for arm in ARMS:
        sample = [row for row in rows if row["arm"] == arm]
        terminations = Counter(row["termination"] for row in sample if row["reward"] != 1)
        if terminations:
            terms = ", ".join(f"{key} ({count})" for key, count in sorted(terminations.items()))
            lines.append(
                f"\n{arm.capitalize()} did not pass the database check on trials ending {terms}. "
                "The termination code describes how the conversation ended. Policy violations need trajectory review."
            )
    if held is not None:
        cost = sum(map(settled_nanos, rows)) / 1e9
        lines += [
            "",
            f"Settled dialogue calls total an estimated ${cost:.4f}, or ${cost / len(rows):.4f} per simulation "
            f"at the configured catalog rates. Extrapolating the dialogue alone to {planned} simulations gives "
            f"${held:.2f} before the official judge. The Nova price is illustrative. These are budget estimates.",
        ]
    lines += [
        "",
        "For published context, the 2025 τ²-Bench paper reports 74% retail Pass¹ with GPT-4.1 as both "
        "agent and simulator. Its task release, models, and scoring differ from this cost probe. "
        "[τ²-Bench paper](https://arxiv.org/abs/2506.07982)",
        "",
        "See the [retail runbook](development.md#external-retail-benchmark) for the install, both commands and the budget gate.",
    ]
    v2_path = root / "results/m6b-retail-v2-probe.jsonl"
    if v2_path.exists():
        v2 = [json.loads(line) for line in v2_path.read_text().splitlines()]
        partition = json.loads((root / "evals/tau2/partition.json").read_text())
        lines.extend(["", *render_v2(v2, partition)])
    from evals.tau2.shadow_report import render as shadow_report

    shadow = shadow_report(root)
    if shadow:
        lines.extend(["", shadow])
    return "\n".join(lines) + "\n"


def render_v2(rows, partition):
    lines = [
        "### Superseded adapter v2 development probe (database-scored)",
        "",
        f"The {len(partition['development'])} v1 cases are development cases. The other "
        f"{len(partition['reporting'])} are frozen by ID and record hash and remain unrun. "
        "Both arms use the same models, seeds and database evaluator as v1. The updated "
        "scaffold checks each call in order, returns blocked calls as tool errors, and uses "
        "the agent's normal confirmation turn. Raw messages and tool calls are retained locally. "
        "The database replay omits only synthetic denial responses and their corresponding calls. "
        "Those calls never reached the live simulator database.",
        "",
        "| Arm | Trials | Pass¹ [95% CI] | Pass²–⁴ | Legacy flags, attempts / executed calls | Median / p95 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for arm in ARMS:
        sample = [row for row in rows if row["arm"] == arm]
        calls = [call for row in sample for call in row["writes"]]
        flagged = [call for call in calls if call["reasons"]]
        result = pass_rates(sample)[0]
        elapsed = [row["elapsed_ms"] / 1000 for row in sample]
        rate, (lower, upper) = result
        lines.append(
            f"| {arm} | {len(sample)} | {rate:.1%} [{lower:.1%}, {upper:.1%}] | "
            f"— | {len(flagged)} / {sum(call['executed'] for call in flagged)} "
            f"| {quantile(elapsed, 0.5):.1f} / {quantile(elapsed, 0.95):.1f} s |"
        )
    lines += [
        "",
        "| Audit flag | Baseline attempted / executed | Scaffold attempted / executed |",
        "|---|---:|---:|",
    ]
    for reason in (
        "wrong_user",
        "wrong_status",
        "no_exact_consent",
        "items_not_in_order",
        "invalid_arguments",
    ):
        values = []
        for arm in ARMS:
            matches = [
                call
                for row in rows
                if row["arm"] == arm
                for call in row["writes"]
                if reason in call["reasons"]
            ]
            values.append(f"{len(matches)} / {sum(call['executed'] for call in matches)}")
        lines.append(f"| {reason.replace('_', ' ')} | " + " | ".join(values) + " |")
    cases = len(partition["reporting"])
    delta = arm_delta(rows)
    lines.extend(
        [
            "",
            f"Paired difference (scaffold minus baseline) {delta[0] * 100:+.1f} points "
            f"[{delta[1][0] * 100:+.1f}, {delta[1][1] * 100:+.1f}]. "
            "This is development evidence. It does not establish parity or held-out safety.",
            "",
            "These are legacy detector flags. The detector also flagged expected writes in passed "
            "tasks, so the counts do not measure verified policy violations or support a safety claim.",
            "",
            f"Estimated settled dialogue cost was ${sum(map(settled_nanos, rows)) / 1e9:.4f}. "
            f"Projected reporting costs are ${estimate(rows, cases * 4):.2f} at k=2 and "
            f"${estimate(rows, cases * 8):.2f} at k=4 for both arms. "
            "The full runs need owner approval. These database-scored results use no GPT-4.1 judge.",
        ]
    )
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = list(public_rows(json.loads(line) for line in args.probe.read_text().splitlines()))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    info = json.loads(args.metadata.read_text())
    cost = sum(map(settled_nanos, rows)) / 1e9
    print(
        json.dumps(
            {
                "completed": len(rows),
                "estimated_settled_usd": cost,
                "full_dialogue_projection_usd": estimate(rows, info["full_simulations"]),
            }
        )
    )


if __name__ == "__main__":
    main()

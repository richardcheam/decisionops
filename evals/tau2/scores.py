"""Summarize frozen retail trials without importing tau2 or making provider calls."""

import argparse
from collections import defaultdict
from math import comb
import json
from pathlib import Path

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
    """The external retail benchmark: the current shadow gate evaluation. Earlier adapter versions are in git history."""
    from evals.tau2.shadow_report import render as shadow_report

    shadow = shadow_report(root)
    if not shadow:
        return ""
    return "\n".join(
        [
            "## External retail benchmark",
            "",
            "The τ²-bench retail tasks are an external check of the write gates. For published context, the 2025 τ²-Bench paper reports "
            "74% retail Pass¹ with GPT-4.1 as both agent and simulator; its task release, models and scoring differ from this evaluation. "
            "[τ²-Bench paper](https://arxiv.org/abs/2506.07982). See the [retail runbook](development.md#external-retail-benchmark) "
            "for the install, both commands and the budget gate.",
            "",
            shadow,
            "",
        ]
    )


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

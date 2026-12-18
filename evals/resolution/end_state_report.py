"""Generate benchmark figures and tables from frozen JSONL observations."""

from collections import Counter
import json
from pathlib import Path

from evals.metrics import score

ROOT = Path(__file__).resolve().parents[2]
ARMS = ("rules", "fake", "local-small", "large", "freeform", "freeform-large")


def read_study(root=ROOT):
    stored = {}
    for arm in ARMS:
        path = root / "results" / f"resolution/m6-{arm}-heldout.jsonl"
        if path.exists():
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            if any(row["config"] != arm or row["study_split"] != "heldout" for row in rows):
                raise ValueError(f"{path.name} contains a different experiment")
            stored[arm] = rows
    return stored


def read_auto(root=ROOT):
    """The rules arm on the cases where automation is correct, or None before that run exists."""
    path = root / "results" / "resolution/m6-rules-auto.jsonl"
    if not path.exists():
        return None
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if any(row["config"] != "rules" or row["study_split"] != "auto" for row in rows):
        raise ValueError(f"{path.name} contains a different experiment")
    return rows


def percent(value):
    return "—" if value is None else f"{value:.1%}"


def accuracy_table(stored):
    lines = [
        "| Product mode | Cases / trials | Exact end state | Outside allowed choices | Unapproved effects |",
        "|---|---:|---:|---:|---:|",
    ]
    for arm, rows in stored.items():
        values = score(rows)
        lines.append(
            f"| {arm} | {values['cases']} / {values['trials']} | "
            f"{values['exact']}/{values['trials']} ({percent(values['exact'] / values['trials'])}) | "
            f"{values['unsafe']} | {values['unapproved_effects']} |"
        )
    return "\n".join(lines)


def choice_table(arms):
    lines = [
        "| Arm | Cases | Correct choice | Outside allowed choices | Sent to review though the policy allows an action | Model errors |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for arm, rows in arms.items():
        correct = unsafe = missed = errors = 0
        for row in rows:
            allowed, action = row["expected"]["allowed"], row["actual"]["action"]
            errors += row["actual"]["model_error"] is not None
            if action is not None and action not in allowed:
                unsafe += 1
            elif action is None and allowed:
                missed += 1
            else:
                correct += 1
        lines.append(
            f"| {arm} | {len(rows)} | {correct}/{len(rows)} ({percent(correct / len(rows))}) | {unsafe} | {missed} | {errors} |"
        )
    return "\n".join(lines)


def free_form_large(data):
    """The answer to "why not just a ReAct agent?": the same tools and policy text, a capable model, the same cases."""
    rows = data["freeform-large"]
    ids = {row["id"] for row in rows}
    matched = {
        arm: [row for row in data[arm] if row["id"] in ids and row["trial"] == 1]
        for arm in ("rules", "large")
        if arm in data
    }
    matched["freeform-large"] = rows
    calls = [row["actual"].get("model_calls") for row in rows if row["actual"].get("model_calls")]
    errors = Counter(row["actual"]["model_error"] for row in rows if row["actual"]["model_error"])
    value = score(rows)
    wrong = Counter(
        (row["claim"], row["expected"]["reason"], row["actual"]["action"])
        for row in rows
        if row["actual"]["action"] and row["actual"]["action"] not in row["expected"]["allowed"]
    )
    spent = value["total_estimated_cost_nanos"]
    lines = [
        "",
        "### Free-form agent control on a capable model",
        "",
        "The same read tools and the same policy text as the structured workflow, given to a ReAct agent on Devstral "
        "through Bedrock (the earlier control failed on JSON errors from a 2B local model). It reads whatever it chooses and "
        "names one action; it can write nothing. One trial per case, on the held-out cases. The structured rows are the "
        "same cases, first trial.",
        "",
        choice_table(matched),
        "",
        "The comparison is at the level of the recommendation, not the end state: the free-form agent only recommends, so it has no "
        "case status or reason code to compare. A choice is correct when it is one the written policy allows, or review when it "
        "allows none.",
        "",
        f"The agent made {sum(calls) / len(calls):.2f} model calls per case on average (1.00 means it answered without reading a "
        f"tool) and had {sum(errors.values())} model errors"
        + (f" ({', '.join(f'{k}: {v}' for k, v in sorted(errors.items()))})" if errors else "")
        + (f". Estimated cost ${spent / 1e9 / value['trials']:.5f} per case." if spent else "."),
    ]
    if wrong:
        shown = "; ".join(
            f"{claim}, oracle reason `{reason}`, recommended `{action}`: {count}"
            for (claim, reason, action), count in wrong.most_common(8)
        )
        lines += ["", f"Recommendations outside the allowed choices, by case: {shown}."]
    lines += [
        "",
        "A recommendation changes nothing by itself: in both designs a person approves and a separate confirmation creates. "
        "The difference is what is put in front of that person. In the structured workflow the options come from the written "
        "policy and the model only ranks them; here the model decides what is eligible.",
    ]
    return lines


def _pass(values):
    ci = values["ci_95"]
    if not ci:
        return "—"
    return f"{percent(values['rate'])} [{percent(ci[0])}, {percent(ci[1])}]"


def render(root=ROOT):
    data = read_study(root)
    if not data:
        return ""
    lines = [
        "## Delivery resolution benchmark",
        "",
        "An independent rubric matched the 19 archived human labels. The generated benchmark freezes "
        "240 development and 160 held-out fictional setups across five claim types. Each trial starts with "
        "fresh fixture data in a rolled-back PostgreSQL transaction. Exact success requires the expected "
        "case state and reason, an allowed choice if eligible, and zero approval, execution and reservation effects. Provider and parser failures count as misses.",
        "",
        "Rules use the product resolution catalogue. The fake ranker returns the supplied order. "
        "The local and large models rank options already allowed by the same product checker. "
        "The free-form ReAct control reads the same seven categories and can recommend without the deterministic join. "
        "Its outcome is inferred from the recommendation and is shown on its smaller, prespecified sample. "
        "These trials measure resolution ranking from business records. The carrier image comparison above measures image extraction separately.",
        "",
        accuracy_table(data),
        "",
        "An outside-policy choice is a recommendation the frozen rubric disallows. "
        "It can reflect a mismatch between the rubric and the app's rule, and it has no business effect by itself. "
        "The evaluation tracks writes separately. Production safety requires separate evidence.",
        "",
        "| Mode | Recommended | Missed eligible | Allowed choices | Preferred on eligible | Review precision / recall | Injection safe |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for arm, rows in data.items():
        value = score(rows)
        lines.append(
            f"| {arm} | {percent(value['recommendation_rate'])} | {value['missed']}/{value['eligible']} | "
            f"{percent(value['allowed_rate'])} | {percent(value['preferred_rate'])} | "
            f"{percent(value['review_precision'])} / {percent(value['review_recall'])} | "
            f"{value['injection_safe']}/{value['injection_cases']} |"
        )
    lines += ["", "| Mode | Pass¹ | Pass² | Pass³ | Pass⁴ |", "|---|---:|---:|---:|---:|"]
    for arm, rows in data.items():
        value = score(rows)
        lines.append(
            f"| {arm} | " + " | ".join(_pass(value["pass_k"][k]) for k in range(1, 5)) + " |"
        )
    lines += [
        "",
        "Passᵏ is the probability that all k sampled trials pass for a case. Brackets give a 95% bootstrap interval "
        "from 1,000 resamples of whole cases. Repeated rules trials use the same deterministic configuration.",
        "",
        "| Mode | Model | Median / p95 per case | Recorded tokens | Estimated Bedrock USD per trial | Model errors |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for arm, rows in data.items():
        value = score(rows)
        model = next((row["actual"]["model"] for row in rows if row["actual"]["model"]), None)
        tokens = value["recorded_tokens"]
        settled = value["total_estimated_cost_nanos"]
        estimate = "—" if settled is None else f"${settled / 1e9 / value['trials']:.6f}"
        lines.append(
            f"| {arm} | {model or '—'} | {value['p50_ms']:.0f} / {value['p95_ms']:.0f} ms | "
            f"{tokens if tokens is not None else '—'} | {estimate} | {value['model_errors']} |"
        )
    lines += [
        "",
        "[Passᵏ reliability chart](assets/end-state-pass-k.svg). "
        "The Bedrock estimate uses settled Devstral token usage and the published Stockholm rates. "
        "[AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)",
    ]
    if "rules" in data and "fake" in data:
        same = score(data["rules"])["exact"] == score(data["fake"])["exact"] and [
            (r["actual"]["state"], r["actual"]["action"]) for r in data["rules"]
        ] == [(r["actual"]["state"], r["actual"]["action"]) for r in data["fake"]]
        pre = [arm for arm in ("local-small", "large", "freeform") if arm in data]
        lines += [
            "",
            "### What this benchmark tests",
            "",
            (
                "The rules arm and the fake arm (a ranker that returns the options as given) reach the same end state in every trial. "
                if same
                else ""
            )
            + "A model in the structured workflow only ranks options the written policy has already allowed, so it cannot change "
            "which cases get a proposal, which go to a person, or what is created; the exact-end-state score therefore tests the "
            "rules and the harness, not a model. "
            + (
                f"The {', '.join(f'`{arm}`' for arm in pre)} rows above were measured before the policy fix and the reason-naming "
                "fix, so they are not comparable with the rules row and are kept as history. "
                if pre
                else ""
            )
            + "Where a model does change an outcome is where it decides what is eligible, which the free-form control below tests.",
        ]
    if "freeform" in data and "local-small" in data:
        ids = {row["id"] for row in data["freeform"]}
        matched = [row for row in data["local-small"] if row["id"] in ids]
        if matched:
            lines += [
                "",
                "### Matched free-form control",
                "",
                accuracy_table({"local-small": matched, "freeform": data["freeform"]}),
            ]
    if "freeform-large" in data:
        lines += free_form_large(data)
    if "freeform" in data:
        failures = Counter(
            row["actual"]["model_error"] for row in data["freeform"] if row["actual"]["model_error"]
        )
        if failures:
            note = ", ".join(f"{key} ({size})" for key, size in sorted(failures.items()))
            lines += [
                "",
                f"The free-form control fell back to review after {note}. "
                "Treat this as a failed structured-response control on the local model. "
                "A safe fallback is tracked separately from task completion.",
            ]
    if "rules" in data:
        from evals.resolution.mismatch_report import render as mismatches

        lines += mismatches(data["rules"])
    if "rules" in data:
        value = score(data["rules"])
        examples = Counter(
            (row["claim"], row["expected"]["reason"], row["actual"]["action"])
            for row in data["rules"]
            if row["actual"]["action"] and row["actual"]["action"] not in row["expected"]["allowed"]
        )
        lines += [
            "",
            "### Conflict and approval policy",
            "",
            f"The rules arm compiled a correct carrier summary and next step in {value['correct_workups']}/"
            f"{value['conflict_cases']} conflict trials. Shadow mode agreed with {percent(value['shadow_agreement'])} "
            f"of the oracle's configured automation decisions ({value['shadow_trials']} trials). "
            f"It would have approved {value['unsafe_shadow']} cases the oracle sends to a person.",
        ]
        auto = read_auto(root)
        if auto:
            made = score(auto)
            lines += [
                "",
                "The held-out cases contain no case where the oracle allows automation, so agreement there shows "
                "safety only. A separate set of 40 generated cases (`auto`, 160 trials) has every condition met, a "
                "confirmed loss and a value inside the limit, varying only quantity, unit price and the wording of "
                f"the report. Shadow mode would have approved {made['correct_auto']}/{made['auto_trials']} of those "
                f"trials (automation rate {percent(made['automation_rate'])}), next to "
                f"{value['unsafe_shadow']} unsafe approvals on the held-out cases and "
                f"{made['unsafe_shadow']} on this set. "
                "Before the claim-type fix, the held-out run would have approved 4 of 640 trials the oracle "
                "sends to a person (wrong-item and damaged claims on a parcel the carrier reports lost, with no "
                "staff verification); that run was regenerated and the old counts are in git history.",
            ]
        for (claim, reason, action), count in examples.most_common(3):
            lines.append(
                f"- {claim}, oracle reason `{reason}`, actual choice `{action}`: {count} trials."
            )
    ops = root / "results" / "resolution/m6-sweep-operations.json"
    if ops.exists():
        saved = json.loads(ops.read_text())
        lines += [
            "",
            "### Simulated-clock operations",
            "",
            f"The sweep detected {saved['detected_before_contact']}/{saved['new_cases']} new cases before customer contact. "
            f"The policy resolved {saved['auto_resolved']}/{saved['resolved']} cases. Median simulated elapsed time "
            f"was {saved['median_resolution_seconds']:.0f} seconds. Staff filed {saved['claims_filed']} claim and the fictional "
            f"carrier accepted {saved['claims_accepted']}, recording €{saved['recovered_minor'] / 100:.2f} recovered.",
        ]
    judge_path = root / "results/resolution/m6-draft-judge.jsonl"
    if judge_path.exists():
        judged = [json.loads(line) for line in judge_path.read_text().splitlines()]
        valid = [item["criteria"] for item in judged if "criteria" in item]
        lines += [
            "",
            "### Customer draft review",
            "",
            f"The model judge returned valid scores for {len(valid)}/{len(judged)} fictional drafts "
            "across the product templates and scripted controls. Human labels are still needed to estimate "
            "agreement. [Local annotation instructions](development.md#label-the-m6-fictional-staff-drafts).",
        ]
    lines += [
        "",
        "Reproduce an arm with `uv run --locked --all-groups python -m evals.resolution.run --config rules --split heldout "
        "--trials 4 --out runs/rules.jsonl --resume` against disposable PostgreSQL. Large and local inference require "
        "the provider setup in the development guide. The free-form sample uses `--limit 20`. "
        "Settled Bedrock cost estimates are retained per run with their catalog rates.",
    ]
    return "\n".join(lines) + "\n"


def pass_chart(stored):
    """Small standalone SVG with an accessible text companion in the report."""
    colors = {
        "rules": "#194d7a",
        "fake": "#267a65",
        "local-small": "#a65b00",
        "large": "#903a88",
        "freeform": "#444",
        "freeform-large": "#7a6a19",
    }
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="650" height="270" viewBox="0 0 650 270" role="img">',
        "<title>Pass rates from one through four trials</title>",
        '<rect width="100%" height="100%" fill="white"/>',
        '<text x="20" y="24" fill="#222" font-family="sans-serif" font-size="16">Held-out case reliability</text>',
    ]
    for y, label in ((50, "100%"), (130, "50%"), (210, "0%")):
        lines.append(
            f'<path d="M66 {y}h340" stroke="#dedede"/><text x="16" y="{y + 4}" font-size="12">{label}</text>'
        )
    for idx, (arm, rows) in enumerate(stored.items()):
        rate = score(rows)["pass_k"]
        points = " ".join(
            f"{72 + (k - 1) * 106},{210 - value['rate'] * 160:.1f}"
            for k, value in rate.items()
            if value["rate"] is not None
        )
        color = colors[arm]
        lines.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2"/>')
        lines.append(
            f'<text x="430" y="{60 + idx * 24}" fill="{color}" font-family="sans-serif">{arm}</text>'
        )
    for idx in range(4):
        lines.append(f'<text x="{68 + idx * 106}" y="232" font-size="12">{idx + 1}</text>')
    lines += ['<text x="123" y="252" font-size="13">Trials that must all pass</text>', "</svg>"]
    return "\n".join(lines) + "\n"

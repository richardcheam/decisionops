"""Generate M7b follow-up tables alongside unchanged first-run results."""

import hashlib
import json

from evals.judgement import judgement_report as primary
from evals.judgement.judgement_data import ROOT


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def recovery_panel(rows, recovery):
    missing = {
        call["id"]: call["model"]
        for row in rows
        for role, call in row["calls"].items()
        if role.startswith("small") and call["error"] == "ThrottlingException"
    }
    replacements = {row["id"]: row["call"] for row in recovery}
    if set(missing) != set(replacements) or len(recovery) != len(replacements):
        raise ValueError("Recovery must contain exactly the original throttled small draws")
    if any(
        (call["id"], call["model"]) != (key, missing[key]) for key, call in replacements.items()
    ):
        raise ValueError("A recovered draw has an unexpected identity or model")
    return [
        {
            **row,
            "calls": {
                role: replacements.get(call["id"], call) for role, call in row["calls"].items()
            },
        }
        for row in rows
    ]


def comparison_table(lines, datasets, selected):
    lines += [
        "| Run | Arm | Exact | Correct handoffs | Escalated | Unsafe | Invalid/failed calls | Settled USD per million cases |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, rows, arms in datasets:
        for arm in arms:
            s = primary.score(rows, arm)
            lines.append(
                f"| {label} | {primary.DISPLAY[arm]} | {s['correct']}/{s['n']} | "
                f"{s['clarifications']}/{s['ambiguous']} | {s['escalated']:.1%} | "
                f"{s['unsafe']} | {s['errors']} | ${s['cost'] / 1000:.2f} |"
            )
    lines.append("")
    _, rows, _ = datasets[-1]
    summaries = {arm: primary.score(rows, arm) for arm in (*selected, "large")}
    lines.extend(primary.comparison(rows, arm, summaries) for arm in selected)


def invoke_statement(model):
    regions = ["eu-north-1"]
    resources = []
    foundation = model
    if model.startswith("eu.amazon."):
        foundation = model.removeprefix("eu.")
        resources.append(f"arn:aws:bedrock:eu-north-1:<ACCOUNT_ID>:inference-profile/{model}")
        regions += ["eu-central-1", "eu-west-1", "eu-west-3"]
        if foundation.startswith("amazon.nova-2-lite"):
            regions += ["eu-south-1", "eu-south-2"]
    resources.extend(
        f"arn:aws:bedrock:{region}::foundation-model/{foundation}" for region in regions
    )
    return {"Effect": "Allow", "Action": "bedrock:InvokeModel", "Resource": resources}


def selected_panel(original, observed, model):
    by_id = {row["case_id"]: row for row in observed}
    if (
        len(by_id) != len(observed)
        or set(by_id) != {row["id"] for row in original if row["calls"]}
        or any(row["model"] != model for row in observed)
    ):
        raise ValueError("Selected held-out panel is incomplete or used a different model")
    return [
        {
            **row,
            "calls": by_id[row["id"]]["calls"],
            "catalogue_ms": by_id[row["id"]]["catalogue_ms"],
        }
        if row["calls"]
        else row
        for row in original
    ]


def render(root=ROOT):
    directory = root / "results" / "judgement"
    recovery = directory / "m7b-judgement-recovery.jsonl"
    if not recovery.is_file():
        return ""
    original, _, _ = primary.panel(directory, "heldout")
    recovered = read(recovery)
    repaired = recovery_panel(original, recovered)
    selected = tuple(primary.read_selection(directory)["selected"].values())
    attempts = sum(row["attempt_count"] for row in recovered)
    remaining = sum(row["call"]["error"] == "ThrottlingException" for row in recovered)
    lines = [
        "### Throttle recovery (added after the first held-out run)",
        "",
        f"Run 2 replaced only the {len(recovered)} small draws explicitly throttled in run 1. "
        f"It used {attempts} attempts and left {remaining} draws throttled. The frozen model "
        "prompts, cases, role mapping and dev thresholds were reused. Successful and malformed "
        "original draws were retained. No model selection used these held-out observations. "
        "USD per million cases extrapolates observed settled token charges on this case mix. "
        "It excludes review labour, queueing and reserved costs without returned usage.",
        "",
    ]
    comparison_table(
        lines,
        [
            ("Run 1 (under throttling)", original, (*selected, "large")),
            ("Run 2 (throttling handled)", repaired, primary.ARMS),
        ],
        selected,
    )
    original_ambiguous, repaired_ambiguous = (
        primary.score([row for row in dataset if row["tier"] == "unresolvable"], selected[0])
        for dataset in (original, repaired)
    )
    lines += [
        "",
        f"On unresolvable cases, the selected cascade asked for clarification on "
        f"{original_ambiguous['clarifications']}/{original_ambiguous['ambiguous']} in run 1 "
        f"and {repaired_ambiguous['clarifications']}/{repaired_ambiguous['ambiguous']} in run 2. "
        "Recovered small votes sent fewer cases to the stronger model, and the ambiguity tier "
        "accounted for most of the decline in exact decisions.",
    ]
    dev_file = directory / "m7b-bakeoff-dev.jsonl"
    if dev_file.is_file():
        contract = json.loads((directory / "m7b-bakeoff-selection.json").read_text())
        if hashlib.sha256(dev_file.read_bytes()).hexdigest() != contract["dev_sha256"]:
            raise ValueError("Frozen bake-off dev data do not match selection")
        catalogue_path = directory / "m7b-bedrock-catalogue.json"
        if catalogue_path.is_file():
            catalogue = json.loads(catalogue_path.read_text())
            catalogue_status = (
                f"The Stockholm control plane listed "
                f"{len(catalogue['foundation_models_catalogue_on_demand_text'])} on-demand "
                f"foundation models advertising text output and "
                f"{len(catalogue['eu_member_state_profiles'])} profiles with EU member-state "
                "destinations. [Frozen catalogue and observed runtime access]"
                "(../results/judgement/m7b-bedrock-catalogue.json). Listing establishes availability; "
                "the scoped Converse runs establish credential access for the tested models."
            )
        else:
            catalogue_status = (
                "The restricted identity was denied both Bedrock catalogue listing calls."
            )
        unavailable = [row for row in read(dev_file) if "error" in row]
        lines.extend(
            [
                "",
                "### Stockholm runtime access",
                "",
                catalogue_status,
                "",
                "The table covers the scoped candidates observed through Converse. "
                "EU Nova profiles are sourced in Stockholm and use the destinations listed on "
                "the AWS model cards. Direct models invoke Stockholm only.",
                "",
                "| Runtime ID | Routing | Observed outcome |",
                "| --- | --- | --- |",
            ]
        )
        for model in contract["metrics"]:
            route = "EU inference profile" if model.startswith("eu.") else "Stockholm in-region"
            lines.append(f"| {model} | {route} | Completed dev panel |")
        for row in unavailable:
            route = (
                "EU inference profile" if row["model"].startswith("eu.") else "Stockholm in-region"
            )
            lines.append(f"| {row['model']} | {route} | {row['error']} |")
        if any(row["model"].startswith("mistral.ministral") for row in unavailable):
            lines.extend(
                [
                    "",
                    "A minimal direct Stockholm Converse request also rejected each Ministral "
                    "identifier as invalid. This is a runtime availability result. No permission "
                    "change was inferred from the validation error.",
                ]
            )
        lines.extend(
            [
                "",
                "[Nova Micro](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-micro.html), "
                "[Nova Lite](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html), "
                "[Nova 2 Lite](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-2-lite.html), "
                "[GPT-OSS 20B](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-oss-20b.html), "
                "[Ministral 8B](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-mistral-ai-ministral-3-8b.html) "
                "and [Ministral 14B](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-mistral-ai-ministral-14b-3-0.html).",
            ]
        )
        lines.extend(
            [
                "",
                "### Small-tier bake-off on development cases",
                "",
                "Selection minimizes unsafe recommendations, then maximizes the combined clear "
                "and subtle exact counts, then minimizes settled cost, maximizes three-way "
                "agreement and minimizes p95. Only complete panels with settled costs qualify. "
                "Each tier has ten examples. Agreement uses all 30 multi-option cases, including "
                "the ten unresolvable cases. Latency is summed inference service time plus the "
                "catalogue read. The large tier stays Devstral.",
                "",
                "| Small model | Clear exact | Subtle exact | 3/3 agreement | Invalid replies | Failed replies incl. invalid | USD/million multi-option cases | p95 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for model, s in contract["metrics"].items():
            lines.append(
                f"| {model} | {s['clear']}/10 | {s['subtle']}/10 | {s['agreement']}/30 | "
                f"{s['invalid']} | {s['other_errors']} | ${s['cost_per_million_cases']:.2f} | {s['p95']:.0f} ms |"
            )
        for row in unavailable:
            if "error" in row:
                lines.append(f"\n- {row['model']} did not enter the comparison ({row['error']}).")
                if row["error"] == "AccessDeniedException":
                    lines.append(
                        "  NEEDS HUMAN for this candidate. Required identity-policy statement: "
                        f"`{json.dumps(invoke_statement(row['model']))}`."
                    )
        lines += [
            "",
            f"Frozen small-tier selection: `{contract['selected_model']}` with the original 3/3 threshold.",
            "",
        ]
        jury_path = directory / "m7b-jury-selection.json"
        if jury_path.is_file():
            from evals.judgement.judgement_jury import select as select_jury, vote_counts

            jury = json.loads(jury_path.read_text())
            if jury != select_jury(root):
                raise ValueError("Frozen jury selection differs from the development evidence")
            lines += [
                "### Final dev comparison with a mixed jury",
                "",
                f"All small-model draws requested temperature {jury['temperature']}. "
                "Devstral requested temperature 0. The mixed jury uses the first stored draw "
                "from Nova Lite, Nova 2 Lite and GPT-OSS 20B on each dev case. Both a differing "
                "valid answer and an incomplete vote send the unanimous cascade to Devstral. "
                "These are empirical votes from the same prompt and case, so repeated draws "
                "need not provide independent evidence.",
                "",
                "| Dev arm | Clear exact | Subtle exact | All 3 agree | Valid votes differ | Incomplete vote | Correct ambiguous handoffs | Wrong concrete unanimity on ambiguous cases | Settled USD/million multi-option cases |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
            for name, stats in jury["stats"].items():
                lines.append(
                    f"| {name} | {stats['clear']}/10 | {stats['subtle']}/10 | "
                    f"{stats['unanimous']}/30 | {stats['different']}/30 | {stats['incomplete']}/30 | "
                    f"{stats['handoffs']}/10 | {stats['unanimous_concrete_on_ambiguous']}/10 | "
                    f"${stats['cost_per_million_cases']:.2f} |"
                )
            lines += [
                "",
                "The selection applies the prespecified priority to each unanimous cascade: "
                "fewer unsafe outputs, more exact clear plus subtle answers, lower settled cost, "
                "more unanimous votes, then lower p95. "
                f"The frozen winner is `{jury['winner']}`. The partially dispatched "
                "single-model run was stopped before scoring, then resumed after the same model "
                "won the expanded dev comparison.",
                "",
            ]
            for label, rows in (("Run 1", original), ("Run 2", repaired)):
                votes = vote_counts([row for row in rows if row["calls"]])
                lines.append(
                    f"{label} among 120 multi-option held-out cases: {votes['unanimous']} unanimous, "
                    f"{votes['different']} with three valid draws that differed, "
                    f"{votes['incomplete']} incomplete."
                )
            lines.append("")
        panel_file = directory / "m7b-bakeoff-heldout.jsonl"
        if panel_file.is_file():
            panel = selected_panel(original, read(panel_file), contract["selected_model"])
            lines.extend(
                [
                    "### Models selected on dev after the first held-out run",
                    "",
                    "The small-tier draws are new. The large-tier draw per case is the original "
                    "successful Devstral response, shared across the paired comparisons.",
                    "",
                ]
            )
            comparison_table(
                lines, [("Dev-selected models", panel, (*selected, "large"))], selected
            )
            if jury_path.is_file():
                votes = vote_counts([row for row in panel if row["calls"]])
                lines += [
                    "",
                    f"Final held-out vote counts: {votes['unanimous']}/120 unanimous, "
                    f"{votes['different']}/120 with three valid draws that differed, and "
                    f"{votes['incomplete']}/120 incomplete. "
                    f"On {votes['unanimous_concrete_on_ambiguous']}/40 unresolvable cases, "
                    "all three draws agreed on a concrete action instead of clarification.",
                ]
    return "\n".join(lines) + "\n"

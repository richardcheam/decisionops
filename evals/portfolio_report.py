"""Generate portfolio claims from frozen evaluation records."""

import hashlib
import json
from statistics import mean

from evals.resolution.end_state_report import ROOT, accuracy_table, read_study
from evals.metrics import quantile, score
from evals.routing.router_metrics import evaluate as evaluate_router
from evals.tau2.shadow_report import family_counts, reporting_allowed


def replace_section(text, name, content):
    start = f"<!-- {name}:start -->"
    end = f"<!-- {name}:end -->"
    before, _, remainder = text.partition(start)
    _, _, after = remainder.partition(end)
    if not remainder or end not in remainder:
        raise ValueError(f"Missing generated section markers for {name}")
    return f"{before}{start}\n{content.strip()}\n{end}{after}"


def shadow_summary(rules):
    return (
        f"{rules['shadow_agreement']:.1%} agreement over {rules['shadow_trials']} trials, "
        f"with {rules['unsafe_shadow']} would-be approvals that the reference policy sends to staff"
    )


def external_summary(root):
    path = root / "results/resolution/m6b-shadow-dev.jsonl"
    if not path.exists():
        return "Pending frozen development observations."
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    off, off_n = family_counts(rows, "structural")["off_reference"]
    expected, expected_n = family_counts(rows, "structural")["expected"]
    success = sum(row["reward"] == 1 for row in rows)
    gate = "met" if reporting_allowed(rows) else "missed"
    return (
        f"The upstream agent passed {success}/{len(rows)} development tasks. Structural gates "
        f"flagged {off}/{off_n} off-reference writes and {expected}/{expected_n} expected writes "
        f"in shadow mode and {gate} the development reporting threshold. "
        "Off-reference writes can be valid alternatives. The consent heuristic also flagged "
        "expected actions, and the benchmark reference does not establish customer consent."
    )


def judgement_summaries(root):
    directory = root / "results" / "judgement"
    if not (directory / "m7b-judgement-heldout.jsonl").exists():
        return []
    from evals.judgement import judgement_report as judgement

    rows, _, _ = judgement.panel(directory, "heldout")
    selection = judgement.read_selection(directory)["selected"]
    summaries = {arm: judgement.score(rows, arm) for arm in (*selection.values(), "large")}
    output = []
    for arm in selection.values():
        values = summaries[arm]
        large = summaries["large"]
        sentence = (
            f"{judgement.DISPLAY[arm]} matched {values['correct']}/{values['n']} "
            f"held-out decisions at ${values['cost'] / 1e9:.6f} estimated settled provider cost "
            f"per case. Large only matched {large['correct']}/{large['n']} at "
            f"${large['cost'] / 1e9:.6f} per case. The cascade made "
            f"{values['unsafe']}/{values['n']} unsafe recommendations under the synthetic rubric. "
            + judgement.comparison(rows, arm, summaries)
        )
        output.append(sentence)
    throttled = sum(
        call["error"] == "ThrottlingException" for row in rows for call in row["calls"].values()
    )
    if throttled:
        output[0] += (
            f" The held-out panel retained {throttled} throttled calls. "
            "Unsettled reservations are separate from the settled costs above."
        )

    final = directory / "m7b-bakeoff-heldout.jsonl"
    receipt = directory / "m7b-jury-selection.json"
    if final.is_file() and receipt.is_file():
        from evals.judgement.judgement_followup_report import read, selected_panel

        choice = json.loads(receipt.read_text())
        retest = selected_panel(rows, read(final), choice["winner"])
        arm = selection["cascade"]
        measured = {name: judgement.score(retest, name) for name in (arm, "large")}
        cascade, large = measured[arm], measured["large"]
        output.append(
            f"Final dev-selected retest with `{choice['winner']}` matched "
            f"{cascade['correct']}/{cascade['n']} at ${cascade['cost'] / 1000:.2f} per "
            f"million cases versus {large['correct']}/{large['n']} at "
            f"${large['cost'] / 1000:.2f} for large only. "
            + judgement.comparison(retest, arm, measured)
        )
    return output


def titan_policy_summary(path, questions, corpus):
    from decisionops.chat.policy_answer import policy_answer
    from evals.retrieval.policy_titan_retest import score as score_retest

    rows = []
    for line in path.read_text().splitlines():
        row = json.loads(line)
        citations = row["citations"]
        rows.append(
            {
                **row,
                "latency_ms": row["total_ms"],
                "cost_usd": 0.0,
                "refused": not citations,
                "answer": policy_answer({"citations": citations})["text"],
            }
        )
    exact, lenient, refusals, errors, p95 = score_retest(rows, questions, corpus)
    answerable = sum(bool(question["grades"]) for question in questions)
    unsupported = len(questions) - answerable
    return (
        f"Titan V2 and MiniLM scored {exact}/{answerable} exact citations, "
        f"{lenient}/{answerable} lenient citations and {refusals}/{unsupported} correct "
        f"refusals with {errors} scope or edition errors in the frozen retest. "
        f"Live Stockholm embeddings plus local retrieval and reranking took {p95:.0f} ms at p95."
    )


def policy_summary(root):
    directory = root / "results" / "retrieval"
    heldout = directory / "m11-policy-retrieval-v2-heldout.jsonl"
    if not heldout.exists():
        return "Pending frozen v2 held-out results."
    from evals.retrieval import policy_v2_eval as policy

    corpus, questions, fingerprint = policy.load_benchmark()
    retest = directory / "m11-policy-titan-selector-heldout.jsonl"
    if retest.is_file():
        return titan_policy_summary(retest, questions["heldout"], corpus)
    selection_path = directory / "m11-policy-retrieval-v2-selection.json"
    selection = policy.load_selection(selection_path, fingerprint)
    expected = policy.select_configuration(
        directory / "m11-policy-retrieval-v2-dev.jsonl", corpus, questions["dev"], fingerprint
    )
    if selection != expected:
        raise ValueError("Frozen policy selection differs from the development evidence")
    by_id = {question["id"]: question for question in questions["heldout"]}
    rows = policy._observations(
        heldout, policy.pairs(questions["heldout"]), fingerprint, "heldout", complete=True
    )
    if (
        rows[0]["environment"]["selection_sha256"]
        != hashlib.sha256(selection_path.read_bytes()).hexdigest()
    ):
        raise ValueError("Held-out policy observations use a different selection")
    chosen = selection["method"]
    if chosen is None:
        return "The v2 development comparisons left no configuration eligible for selection."
    editions = policy.active_editions(corpus)
    points = [
        policy.score_item(by_id[row["id"]], row, corpus, editions)
        for row in rows
        if row["method"] == chosen
    ]
    recall = mean(point["recall_at_5"] for point in points if point["recall_at_5"] is not None)
    answered = [
        point["citation_correct"] for point in points if point["citation_correct"] is not None
    ]
    refusals = [
        point["refusal_correct"] for point in points if point["refusal_correct"] is not None
    ]
    versions = sum(point["wrong_version_citations"] for point in points)
    scope = sum(point["wrong_scope_citations"] for point in points)
    p95 = quantile([point["latency_ms"] for point in points], 0.95)
    return (
        f"{policy.LADDER[chosen][0]} reached {recall:.1%} recall@5, answered "
        f"{sum(answered)}/{len(answered)} supported questions completely and correctly refused "
        f"{sum(refusals)}/{len(refusals)} unsupported questions. It returned {versions} wrong-edition "
        f"and {scope} wrong-scope citations across {len(points)} held-out fictional queries. "
        f"Retrieval and quote formatting took {p95:.0f} ms at p95."
    )


def scale_summary(root):
    directory = root / "results/scale/m11-scale"
    sizes = [100_000, 1_000_000]
    if not directory.is_dir():
        return "Pending frozen vector-scale results."
    from evals.scale.m11_scale_report import NAMES, collect

    points = collect(directory, sizes, smoke=False)
    comparisons = []
    for size in sizes:
        unfiltered = [row for row in points if row["size"] == size and row["filter"] == "all"]
        exact = next(row for row in unfiltered if row["arm"] == "exact")
        qualified = [row for row in unfiltered if row["arm"] != "exact" and row["recall"] >= 0.95]
        if qualified:
            best = min(qualified, key=lambda row: row["p95"])
            approximate = (
                f"{NAMES[best['arm']]} reached {best['recall']:.1%} recall@10 "
                f"at {best['p95']:.2f} ms p95"
            )
        else:
            approximate = "all approximate settings fell below the report's recall target"
        comparisons.append(
            f"At {size:,} vectors, exact search took {exact['p95']:.2f} ms p95 and "
            f"{approximate} ({exact['query_count']} queries)."
        )
    return (
        " ".join(comparisons)
        + " These are unfiltered, single-client SIFT comparisons. See the scale report for filters and resource use."
    )


def abcd_summary(root):
    abcd = next((row for row in evaluate_router(root) if row[0] == "abcd"), None)
    if abcd is None:
        return "Pending frozen ABCD routing observations."
    _, _, count, baseline, tuned = abcd
    return (
        f"On {count} turns, customer routing accuracy moved from {baseline['accuracy']:.1%} "
        f"to {tuned['accuracy']:.1%}, while expected calibration error rose from "
        f"{baseline['ece']:.1%} to {tuned['ece']:.1%}."
    )


def live_gate_summary(root=ROOT):
    """One sentence from the saved output of the live gate (`results/live-gates/m19-live-gate/`), or a plain pending note."""
    story = root / "results/live-gates/m19-live-gate/story.json"
    trace = root / "results/live-gates/m19-live-gate/langfuse.json"
    if not story.exists() or not trace.exists():
        return "Pending the saved live gate output."
    saved = json.loads(story.read_text(encoding="utf-8"))
    result, seconds = saved["gate"], saved["story_seconds"]
    langfuse = json.loads(trace.read_text(encoding="utf-8"))
    problems = sum(langfuse["problems"].values())
    return (
        f"The demo story ran end to end against live Bedrock in {seconds} s. "
        f"{result['model_answers']}/{result['specialist_decisions']} specialist decisions came from the models "
        f"({result['fallback_decisions']} fallbacks), {result['operations']} operations were created and "
        f"{result['claims']} claim was filed, for ${float(result['spent_usd']):.4f}. "
        f"Langfuse recorded {langfuse['copilot_turns']} Copilot turns and {problems} trace problems."
    )


def evaluation_by_source(root=ROOT):
    """The table of evaluation sources and the generated safety suite, for `docs/evaluation.md`."""
    study = read_study(root)
    rules = score(study["rules"])
    shadow = shadow_summary(rules)
    return [
        "| Evaluation source | What it tested | Result |",
        "| --- | --- | --- |",
        f"| τ²-bench retail development | Upstream agent with non-interfering write gates | {external_summary(root)} |",
        f"| ABCD human-written role-play | Customer intent routing | {abcd_summary(root)} |",
        f"| Generated delivery safety suite | End states, policy shadow decisions and side effects | {shadow.capitalize()}. |",
        "",
        "### Generated delivery safety suite",
        "",
        accuracy_table(study),
    ]


def detailed(root=ROOT):
    """The headline results the README does not carry, for `docs/evaluation.md`."""
    judgement = judgement_summaries(root)
    lines = [
        "## Other headline results",
        "",
        "The README carries three headline numbers. The others are here, with the methods that produced them.",
        "",
        *(
            [f"- **Cost and accuracy on held-out judgement cases.** {line}" for line in judgement]
            if judgement
            else ["- **Cost and accuracy on held-out judgement cases.** Pending frozen results."]
        ),
        f"- **Policy retrieval quality.** {policy_summary(root)}",
        f"- **Vector search at scale.** {scale_summary(root)}",
        "",
        "## Evaluation by data source",
        "",
        *evaluation_by_source(root),
        "",
        "### External check on τ²-bench retail",
        "",
        external_summary(root),
        "",
    ]
    return "\n".join(lines)


def render(root=ROOT):
    study = read_study(root)
    rules = score(study["rules"])
    shadow = shadow_summary(rules)
    judgement = judgement_summaries(root)
    policy = policy_summary(root)
    scale = scale_summary(root)
    external = external_summary(root)
    abcd = abcd_summary(root)
    headlines = [
        f"- **Approval policy in shadow mode.** {shadow.capitalize()}.",
        f"- **Delivery safety suite.** {rules['unapproved_effects']}/{rules['trials']} "
        f"trials produced an unapproved business effect. The reference rubric rejected "
        f"{rules['unsafe']}/{rules['trials']} recommendations in the rules arm.",
        f"- **Live end-to-end gate.** {live_gate_summary(root)}",
    ]
    table = "\n".join(evaluation_by_source(root))
    operations = json.loads((root / "results/resolution/m6-sweep-operations.json").read_text())
    measured = "\n\n".join(
        [
            f"Shadow mode recorded {shadow}. In the generated suite, the deterministic workflow "
            f"reached the complete expected end state in {rules['exact']}/{rules['trials']} trials. "
            f"The reference rejected {rules['unsafe']} recommendations. "
            f"{rules['unapproved_effects']}/{rules['trials']} trials produced an approval, "
            "execution or reservation outside the review flow.",
            *(judgement or ["The held-out judgement comparison is pending frozen results."]),
            policy,
            scale,
            f"On external retail tasks, {external[0].lower() + external[1:]}",
            abcd,
            f"In the simulated-clock run, the sweep detected {operations['detected_before_contact']}/"
            f"{operations['new_cases']} new cases before customer contact. The policy automatically "
            f"resolved {operations['auto_resolved']}/{operations['resolved']} resolved cases, with "
            f"a median simulated elapsed time of {operations['median_resolution_seconds']:.0f} seconds. "
            f"The fictional carrier accepted {operations['claims_accepted']}/{operations['claims_filed']} "
            f"filed claims and the receipt recorded €{operations['recovered_minor'] / 100:.2f}.",
        ]
    )
    return "\n".join(headlines), external, table, measured


def cv_line(root=ROOT):
    rules = score(read_study(root)["rules"])
    judgement = judgement_summaries(root)
    headline = judgement[0].split(". Large only", 1)[0].removesuffix(".") if judgement else ""
    return (
        "Built DecisionOps, a LangGraph/PostgreSQL delivery-exception system with evidence, "
        f"exact-proposal approval and recovery ({rules['exact']}/{rules['trials']} expected end "
        f"states, {rules['unapproved_effects']}/{rules['trials']} unapproved effects and "
        f"{rules['unsafe']}/{rules['trials']} outside-rubric recommendations in held-out "
        f"synthetic rules trials{f', {headline}' if headline else ''})."
    )

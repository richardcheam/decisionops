"""Render policy evaluation tables from immutable question-level observations."""

import argparse
import hashlib
from math import sqrt
from pathlib import Path
from random import Random
from statistics import mean

from evals.metrics import bootstrap, quantile
from evals.policy_retrieval import RESULTS as V1_RESULTS
from evals.policy_retrieval import read_jsonl
from evals.policy_v2_eval import (
    DEV_RESULTS,
    LADDER,
    RESULTS,
    SELECTION,
    TYPES,
    _observations,
    active_editions,
    load_benchmark,
    load_selection,
    pairs,
    score_item,
    select_configuration,
)


def _wilson(values):
    z = 1.959963984540054
    n = len(values)
    center = mean(values)
    denominator = 1 + z**2 / n
    adjusted = (center + z**2 / (2 * n)) / denominator
    width = z * sqrt((center * (1 - center) + z**2 / (4 * n)) / n) / denominator
    return max(0, adjusted - width), min(1, adjusted + width)


def _metric(points, field, *, binary=False, formatter=".1%"):
    values = [point[field] for point in points if point[field] is not None]
    if not values:
        return "—"
    lower, upper = _wilson(values) if binary else bootstrap(values)
    return f"{mean(values):{formatter}} [{lower:{formatter}}, {upper:{formatter}}]"


def _latency(points, q, *, uncertainty):
    values = [point["latency_ms"] for point in points]
    estimate = quantile(values, q)
    if not uncertainty:
        return f"{estimate:.2f}"
    rng = Random(562026)
    samples = [quantile(rng.choices(values, k=len(values)), q) for _ in range(1000)]
    return f"{estimate:.2f} [{quantile(samples, 0.025):.2f}, {quantile(samples, 0.975):.2f}]"


def _line(name, points, *, uncertainty=False):
    versions = sum(point["wrong_version_citations"] for point in points)
    scope_errors = sum(point["wrong_scope_citations"] for point in points)
    cost = mean(point["cost_usd"] for point in points)
    return (
        "| "
        + " | ".join(
            [
                name,
                str(len(points)),
                _metric(points, "recall_at_5"),
                _metric(points, "mrr", formatter=".3f"),
                _metric(points, "ndcg_at_10", formatter=".3f"),
                _metric(points, "support_precision"),
                _metric(points, "citation_correct", binary=True),
                _metric(points, "refusal_correct", binary=True),
                f"{versions} / {scope_errors}",
                _latency(points, 0.50, uncertainty=uncertainty),
                _latency(points, 0.95, uncertainty=uncertainty),
                f"${cost:.6f}",
            ]
        )
        + " |"
    )


def _table(grouped, *, uncertainty=False):
    return [
        "| Retrieval | n | Recall@5 | MRR | nDCG@10 | Citation support | Complete answer | Correct refusal | Wrong version / scope | p50 ms | p95 ms | Billed/query |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        *[
            _line(LADDER[method][0], points, uncertainty=uncertainty)
            for method, points in grouped.items()
            if points
        ],
    ]


def _v1_reference():
    records = [row for row in read_jsonl(V1_RESULTS) if row["method"] == "lexical"]
    if not records:
        raise ValueError("Missing historical v1 lexical baseline records")
    scores = [
        f"{sum(row[field] for row in records)}/{len(records)}"
        for field in ("hit_at_1", "hit_at_3", "citation_correct")
    ]
    return [
        "### Historical v1 baseline",
        "",
        "The earlier evaluation used its original corpus and question set. The paired lexical row above replays the same v1 scoring formula over the v2 corpus with the same scope as the other v2 methods.",
        "",
        "| Original configuration | n | Hit@1 | Hit@3 | Correct citations |",
        "|---|---:|---:|---:|---:|",
        "| " + " | ".join(["V1 lexical", str(len(records)), *scores]) + " |",
        "",
    ]


def render(results_path=RESULTS, *, dev_path=DEV_RESULTS, selection_path=SELECTION):
    if not results_path.exists():
        return ""
    corpus, questions, fingerprint = load_benchmark()
    selection = load_selection(selection_path, fingerprint)
    reproduced = select_configuration(dev_path, corpus, questions["dev"], fingerprint)
    if selection != reproduced:
        raise ValueError("Frozen policy selection cannot be reproduced from dev observations")
    rows = _observations(
        results_path, pairs(questions["heldout"]), fingerprint, "heldout", complete=True
    )
    environment = rows[0]["environment"]
    if environment["selection_sha256"] != hashlib.sha256(selection_path.read_bytes()).hexdigest():
        raise ValueError("Held-out observations do not use the frozen development selection")
    editions = active_editions(corpus)
    by_id = {q["id"]: q for q in questions["heldout"]}
    points = {method: [] for method in LADDER}
    for row in rows:
        q = by_id[row["id"]]
        points[row["method"]].append({"type": q["type"], **score_item(q, row, corpus, editions)})
    chosen = selection["method"]
    authoritative = sum(clause["authoritative"] for clause in corpus.values())
    lines = [
        "## Policy retrieval v2 ablation",
        "",
        f"The fictional corpus contains {len(corpus)} clauses, of which {authoritative} are authoritative. "
        f"The benchmark has {len(questions['dev'])} development questions and {len(by_id)} held-out questions, "
        "labelled by one author against the policy texts before retrieval. Hard filters use store, source "
        "language, authority and the edition in force on the case date. The v1 lexical formula was also "
        "run on the same filtered v2 clauses.",
        "",
        "Recall@5 is the fraction of required clauses in the first five results. MRR uses the first required "
        "clause. nDCG@10 gives extra credit to necessary evidence over contextual support. Citation support "
        "averages the fraction of returned citations that carry the correct source text and answer the question "
        "or directly add relevant context. A complete answer quotes every required clause and only cites relevant "
        "clauses. The assistant quotes up to two clauses. Correct refusal is scored on unsupported questions. "
        "Wrong versions and wrong store or language are counted per citation. Quality and latency intervals are "
        "95% intervals over questions using percentile bootstrap, with Wilson intervals for the complete-answer "
        "and refusal rates. The small synthetic question groups limit how much these intervals tell us about support traffic.",
        "",
        "The dense ablation rung requires cosine similarity of at least 0.40. After the initial "
        "development results showed weak refusal, we added a 0.50 candidate for development-only "
        "configuration selection. Both settings were frozen before any held-out retrieval.",
        "",
        f"The serial run used {environment['embedder']} and {environment['reranker']} on "
        f"{environment['cpu']} ({environment['device']}). Latency covers query processing, retrieval and "
        "quote formatting after one development warm-up query per configuration. Cost records provider billing. "
        "Local hardware, electricity and indexing time are outside that metric.",
        "",
    ]
    if chosen:
        diagnostic = selection["diagnostics"][chosen]
        measured = points[chosen]
        errors = sum(p["wrong_version_citations"] for p in measured)
        p95 = quantile([point["latency_ms"] for point in measured], 0.95)
        refusals = [
            point["refusal_correct"] for point in measured if point["refusal_correct"] is not None
        ]
        lines.extend(
            [
                f"Development selected **{LADDER[chosen][0]}** at {diagnostic['p95_ms']:.2f} ms p95 "
                f"against a {diagnostic['budget_ms']} ms budget. The rule gates on the development p95 and "
                "zero store, language and version errors, then ranks by the mean of complete-answer and correct-refusal "
                "rates, with nDCG@10 and latency as tie-breakers. The configuration was frozen before held-out retrieval. "
                f"On held-out questions, it took {p95:.2f} ms at p95, produced {errors} wrong-version citations "
                f"and correctly refused {sum(refusals)}/{len(refusals)} unsupported questions.",
                "",
            ]
        )
        if p95 > diagnostic["budget_ms"]:
            lines.extend(
                [
                    "The selected dense profile exceeded the held-out latency budget. The demo keeps "
                    "its full-text default. Unsupported queries still receive unrelated clauses in "
                    "some cases, so the dense profile is an opt-in aid for staff review.",
                    "",
                ]
            )
    else:
        lines += ["No measured development configuration met its latency and citation gates.", ""]
    lines.extend(
        _table(
            {method: value for method, value in points.items() if method != "rewrite"},
            uncertainty=True,
        )
    )
    delivered = sum(p["parent_context"] for p in points["parent"])
    cited = sum(p["citations"] for p in points["parent"])
    lines.extend(
        [
            "",
            f"Parent expansion returned verified parent context for {delivered}/{cited} cited clauses. "
            "The parent is available as evidence context. Ranking and the assistant's extractive response use the child clause.",
            "",
            *_v1_reference(),
            "### Held-out results by question type",
            "",
            "Question groups use the same configurations as the full set. Rewriting applies to follow-ups with an identified prior policy turn.",
            "",
        ]
    )
    for kind in TYPES:
        lines.extend(
            [
                f"#### {kind.replace('_', ' ').capitalize()}",
                "",
                *_table(
                    {
                        method: [p for p in rows if p["type"] == kind]
                        for method, rows in points.items()
                    },
                    uncertainty=True,
                ),
                "",
            ]
        )
    rewritten = [row for row in rows if row["method"] == "rewrite"]
    changed = sum(row["query_used"] != by_id[row["id"]]["query"] for row in rewritten)
    lines.extend(
        [
            f"The shared follow-up rewrite changed {changed}/{len(rewritten)} conversational queries. "
            "This experiment supplies the preceding policy turn and measures retrieval from that context. "
            "It does not measure whether the assistant detects a policy follow-up in live conversations.",
            "",
            "Replay the reported scores from [development observations](../results/m11-policy-retrieval-v2-dev.jsonl), "
            "the [frozen selection](../results/m11-policy-retrieval-v2-selection.json) and "
            "[held-out observations](../results/m11-policy-retrieval-v2-heldout.jsonl).",
            "",
        ]
    )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--dev-results", type=Path, default=DEV_RESULTS)
    parser.add_argument("--selection", type=Path, default=SELECTION)
    args = parser.parse_args()
    report = render(args.results, dev_path=args.dev_results, selection_path=args.selection)
    if report:
        print(report)


if __name__ == "__main__":
    main()

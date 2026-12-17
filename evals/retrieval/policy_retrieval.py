"""Score policy-clause retrieval on a frozen fictional scenario set."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "data/commerce/policy-retrieval-v1/scenarios.jsonl"
RESULTS = ROOT / "results/retrieval/m11-policy-retrieval-v1.jsonl"
METHODS = {"lexical": "Lexical fallback", "pgvector": "pgvector with local word features"}


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def evaluate(method, connection, scenario):
    from decisionops.store.policy_citations import get_clause, search

    matches, used = search(scenario["query"], connection, limit=3)
    if used != method:
        raise RuntimeError(f"Requested {method}, but retrieval used {used}")
    reference = (scenario["document"], scenario["section"])
    expected = get_clause(*reference)
    if expected is None or scenario["quote"] not in expected.text:
        raise ValueError(f"{scenario['id']} refers to a missing clause or quotation")
    candidates = [(clause.document, clause.section) for clause in matches]
    citation = matches[0].citation() if matches else None
    return {
        "id": scenario["id"],
        "method": method,
        "candidates": candidates,
        "citation": citation,
        "hit_at_1": reference in candidates[:1],
        "hit_at_3": reference in candidates,
        "citation_correct": bool(
            citation
            and (citation["document"], citation["section"]) == reference
            and citation["href"] == f"/api/policies/{scenario['document']}/{scenario['section']}"
            and citation["text"] == expected.text
            and scenario["quote"] in citation["text"]
        ),
    }


def render(results_path=RESULTS):
    if not results_path.exists():
        return ""
    records = read_jsonl(results_path)
    scenarios = read_jsonl(SCENARIOS)
    expected_ids = {row["id"] for row in scenarios}
    if {(row["id"], row["method"]) for row in records} != {
        (scenario_id, method) for scenario_id in expected_ids for method in METHODS
    } or len(records) != len(expected_ids) * len(METHODS):
        raise ValueError("Policy report requires each frozen scenario once per retrieval backend")
    lines = [
        "## Policy clause retrieval",
        "",
        f"The same {len(scenarios)} hand-authored fictional policy questions were run through both "
        "retrieval backends. Hit@k counts whether the labelled clause appears among the first k "
        "results. Citation correctness requires the top result to carry the expected document, clause, "
        "source text and staff link. All cases remain in the denominator.",
        "",
        "| Backend | Hit@1 | Hit@3 | Correct citations |",
        "|---|---:|---:|---:|",
    ]
    for method, name in METHODS.items():
        subset = [row for row in records if row["method"] == method]
        scores = [
            f"{sum(row[key] for row in subset)}/{len(subset)}"
            for key in ("hit_at_1", "hit_at_3", "citation_correct")
        ]
        lines.append("| " + " | ".join([name, *scores]) + " |")
    lines.extend(
        [
            "",
            "These scenarios cover a small fictional corpus and include questions with little word "
            "overlap. They measure agreement with scenario labels. Staff case citations use a separate "
            "applicability check against the version of the policy read for the case. The approval policy "
            "continues to use deterministic rules over business records.",
            "",
            "The pgvector backend ranks clause vectors by cosine distance. The default PostgreSQL "
            "image uses lexical retrieval. To use pgvector, install its server extension for the Commerce "
            "database and run `CREATE EXTENSION IF NOT EXISTS vector` there as an administrator. "
            "Reproduce the scores with the [scenario file](../data/commerce/policy-retrieval-v1/scenarios.jsonl) "
            "and [saved observations](../results/retrieval/m11-policy-retrieval-v1.jsonl).",
            "",
            "    uv run --locked --group commerce python -m evals.retrieval.policy_retrieval --method lexical --out runs/policy-retrieval.jsonl --resume",
            "    uv run --locked --group commerce python -m evals.retrieval.policy_retrieval --method pgvector --out runs/policy-retrieval.jsonl --resume",
            "",
            "For the pgvector run, set `COMMERCE_TEST_DATABASE_URL` to an isolated database with the extension enabled.",
            "",
        ]
    )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    prior = read_jsonl(args.out) if args.resume and args.out.exists() else []
    seen = {(row["method"], row["id"]) for row in prior}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        connection = None
        if args.method == "pgvector":
            from sqlalchemy import create_engine

            url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
            if not url:
                parser.error("Set COMMERCE_TEST_DATABASE_URL to an isolated pgvector database")
            engine = create_engine(url)
            stack.callback(engine.dispose)
            connection = stack.enter_context(engine.begin())
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        stream = stack.enter_context(args.out.open("a" if args.resume else "w", encoding="utf-8"))
        for scenario in read_jsonl(SCENARIOS):
            if (args.method, scenario["id"]) not in seen:
                json.dump(evaluate(args.method, connection, scenario), stream, ensure_ascii=False)
                stream.write("\n")
                stream.flush()


if __name__ == "__main__":
    main()

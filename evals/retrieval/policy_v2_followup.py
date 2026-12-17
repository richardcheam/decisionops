"""Measure policy reranking on development questions after the first held-out run."""

import argparse
from contextlib import redirect_stdout
from datetime import date
from hashlib import sha256
from io import StringIO
import json
from math import isfinite, nextafter, inf
import os
from pathlib import Path
from statistics import mean
from time import perf_counter

from evals.metrics import quantile
from evals.retrieval.policy_v2_eval import (
    DATA,
    DEV_RESULTS,
    LADDER,
    ROOT,
    active_editions,
    score_item,
)

BGE = "BAAI/bge-reranker-v2-m3"
FROZEN = ROOT / "results/retrieval/m11-policy-retrieval-v2-followup-dev.jsonl"


def inputs():
    files = [DATA / "clauses.jsonl", DATA / "dev.jsonl"]
    corpus, questions = (
        [json.loads(line) for line in file.read_text().splitlines()] for file in files
    )
    return {row["clause_id"]: row for row in corpus}, questions


def measure(connection, question, embedder, reranker):
    from decisionops.store.policy_search import SearchOptions, search_policy

    query = question["query"]
    scope = {
        "store_id": question["store_id"],
        "language": question["language"],
        "as_of": date.fromisoformat(question["as_of"]),
    }
    row = {"id": question["id"], "model": reranker.model_id}
    for pool in ("dense", "hybrid"):
        start = perf_counter()
        candidates = search_policy(
            connection,
            query,
            **scope,
            options=SearchOptions(**LADDER[pool][1]),
            embedder=embedder,
            limit=30 if pool == "hybrid" else 10,
        )
        retrieved = perf_counter()
        # The gate scores only what the untouched dense list would show at the top.
        passages = [clause.passage(pool == "hybrid") for clause in candidates]
        passages = passages if pool == "hybrid" else passages[:5]
        scores = reranker.score(query, passages) if passages else []
        if len(scores) != len(passages) or not all(isfinite(score) for score in scores):
            raise ValueError(f"{reranker.model_id} returned invalid scores")
        row[pool] = {
            "ids": [clause.clause_id for clause in candidates],
            "scores": scores,
            "retrieval_ms": (retrieved - start) * 1000,
            "scoring_ms": (perf_counter() - retrieved) * 1000,
        }
    return row


def ranking(row, arm, threshold=None):
    if arm == "dense":
        return row["dense"]["ids"]
    if arm == "hybrid":
        return row["hybrid"]["ids"][:10]
    if arm == "gate":
        dense = row["dense"]
        return dense["ids"] if max(dense["scores"], default=-inf) >= threshold else []
    pool = row["dense"] if arm == "dense_select" else row["hybrid"]
    ranked = sorted(
        zip(pool["ids"][: len(pool["scores"])], pool["scores"], strict=True),
        key=lambda pair: -pair[1],
    )
    return [cid for cid, score in ranked if threshold is None or score >= threshold][:10]


def statistics(rows, corpus, questions, arm, threshold=None):
    from decisionops.chat.policy_answer import policy_answer

    editions = active_editions(corpus)
    points = []
    for row in rows:
        ids = ranking(row, arm, threshold)
        citations = [{**corpus[cid], "href": f"/api/policies/v2/{cid}"} for cid in ids[:2]]
        answer = policy_answer({"citations": citations})["text"]
        point = score_item(
            questions[row["id"]],
            {
                "candidates": ids,
                "citations": citations,
                "answer": answer,
                "refused": not ids,
                "latency_ms": 0,
                "cost_usd": 0,
            },
            corpus,
            editions,
        )
        points.append(point)
    latency_pool = "dense" if arm in {"dense", "gate", "dense_select"} else "hybrid"
    return {
        **{
            metric: mean(point[metric] for point in points if point[metric] is not None)
            for metric in ("recall_at_5", "citation_correct", "refusal_correct")
        },
        "scope_errors": sum(
            point["wrong_version_citations"] + point["wrong_scope_citations"] for point in points
        ),
        "p95_ms": quantile(
            [
                row[latency_pool]["retrieval_ms"]
                + (row[latency_pool]["scoring_ms"] if arm not in {"dense", "hybrid"} else 0)
                for row in rows
            ],
            0.95,
        ),
    }


def select(rows, corpus, questions, arm):
    pool = "dense" if arm in {"gate", "dense_select"} else "hybrid"
    scores = sorted({score for row in rows for score in row[pool]["scores"]})
    candidates = [*scores, nextafter(scores[-1], inf)]

    def objective(threshold):
        stats = statistics(rows, corpus, questions, arm, threshold)
        return (
            (stats["citation_correct"] + stats["refusal_correct"]) / 2,
            stats["citation_correct"],
            stats["recall_at_5"],
            -threshold,
        )

    return max(candidates, key=objective)


def report(path):
    corpus, dev = inputs()
    questions = {q["id"]: q for q in dev}
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    models = sorted({row["model"] for row in rows})
    if len(models) != 2 or any(
        sorted(row["id"] for row in rows if row["model"] == model) != sorted(questions)
        for model in models
    ):
        raise ValueError(
            "Both models must complete the original development questions exactly once"
        )
    print(
        "| Reranker | Arm | Threshold | Recall@5 | Exact citation | Unsupported refused | Scope/version errors | Local p95 |"
    )
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    editions = active_editions(corpus)
    lexical = [
        score_item(questions[row["id"]], row, corpus, editions)
        for row in map(json.loads, DEV_RESULTS.read_text().splitlines())
        if row["method"] == "postgres_fts"
    ]
    recall, citation, refusal = (
        mean(point[key] for point in lexical if point[key] is not None)
        for key in ("recall_at_5", "citation_correct", "refusal_correct")
    )
    errors = sum(
        point["wrong_scope_citations"] + point["wrong_version_citations"] for point in lexical
    )
    p95 = quantile([point["latency_ms"] for point in lexical], 0.95)
    print(
        f"| — | Full-text (original dev run) | — | {recall:.1%} | {citation:.1%} | "
        f"{refusal:.1%} | {errors} | {p95:.0f} ms |"
    )
    for model in models:
        measured = [row for row in rows if row["model"] == model]
        variants = [
            ("dense", None, "Dense ranking only"),
            ("hybrid", None, "Hybrid ranking only"),
            ("rerank", None, "Rerank only"),
            (
                "rerank",
                select(measured, corpus, questions, "rerank") if model == BGE else -3.0,
                "Rerank + passage abstention",
            ),
            ("gate", select(measured, corpus, questions, "gate"), "Dense ranking + refusal gate"),
        ]
        for arm, threshold, label in variants:
            s = statistics(measured, corpus, questions, arm, threshold)
            shown = "—" if threshold is None else repr(threshold)
            print(
                f"| {model} | {label} | {shown} | {s['recall_at_5']:.1%} | "
                f"{s['citation_correct']:.1%} | {s['refusal_correct']:.1%} | "
                f"{s['scope_errors']} | {s['p95_ms']:.0f} ms |"
            )


def production_latency(root):
    path = root / "results/retrieval/m11-policy-titan-latency-dev.jsonl"
    if not path.is_file():
        return ""
    corpus, questions = inputs()
    dev = {q["id"]: q for q in questions}
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if sorted(row["id"] for row in rows) != sorted(dev):
        raise ValueError("Incomplete Titan development results")
    ranked = [
        {"id": row["id"], "dense": {"ids": row["candidates"], "retrieval_ms": row["total_ms"]}}
        for row in rows
    ]
    quality = statistics(ranked, corpus, dev, "dense")
    lines = [
        "\n#### Production embedding path (added after the first held-out run)",
        "",
        f"From the laptop, {len(rows)} serial development queries used Titan Text Embeddings V2 "
        "in Stockholm, then searched a separate Titan-backed PostgreSQL index on loopback. "
        "The Bedrock client was warm from indexing. This timing excludes the staff assistant, "
        "browser, and a hosted app-to-database network hop.",
        "",
        "| Stage | p50 | p95 |",
        "| --- | ---: | ---: |",
    ]
    for label, field in (
        ("Bedrock embedding", "embedding_ms"),
        ("Scoped retrieval and ranking", "retrieval_ms"),
        ("Combined", "total_ms"),
    ):
        values = [row[field] for row in rows]
        lines.append(
            f"| {label} | {quantile(values, 0.5):.1f} ms | {quantile(values, 0.95):.1f} ms |"
        )
    lines += [
        "",
        f"The unthresholded Titan ranking reached {quality['recall_at_5']:.1%} recall@5, "
        f"{quality['citation_correct']:.1%} exact citation and {quality['refusal_correct']:.1%} "
        "correct unsupported refusal on dev. The independent retest below used a frozen MiniLM gate.",
        "",
    ]
    return "\n".join(lines)


def _render_dense_selector(root):
    from evals.retrieval.policy_dense_selector import render_selector
    from evals.retrieval.policy_titan_retest import render_retest

    return render_selector(root) + render_retest(root)


def render(root=ROOT):
    records = root / FROZEN.relative_to(ROOT)
    if not records.is_file():
        return ""
    table = StringIO()
    with redirect_stdout(table):
        report(records)
    return (
        "### Policy reranking follow-up (added after the first held-out run)\n\n"
        "The original 45 development questions (40 answerable, five unsupported) are the only questions used below. "
        "Reranking uses the same up-to-30 hybrid candidates with or without a passage "
        "cutoff. The standalone refusal gate scores the top five dense results. It "
        "keeps the original order when the highest score meets the threshold and "
        "returns no citations otherwise. This also suppresses hits from recall when "
        "the system refuses. The original MiniLM passage cutoff is −3. The BGE "
        "passage cutoff and both refusal gates were selected on this development set "
        "by balancing exact citation and unsupported refusal rates. These are "
        "in-sample results. Latencies cover local query embedding, scoped PostgreSQL "
        "retrieval and reranker scoring where used.\n\n"
        + table.getvalue()
        + "\nThe held-out results above are frozen.\n"
        + production_latency(root)
        + _render_dense_selector(root)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=FROZEN)
    parser.add_argument("--bge-dir", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.report:
        report(args.out)
        return
    if not args.bge_dir:
        parser.error("--bge-dir is required for measurement")

    from sqlalchemy import create_engine

    from decisionops.llm.policy_models import LocalReranker, PolicyModelSettings

    _, questions = inputs()
    settings = PolicyModelSettings.from_env()
    embedder = settings.embedder()
    if settings.embedding_provider != "ollama":
        parser.error("this comparison uses the original local embeddings")
    models = [
        settings.reranker(),
        LocalReranker(args.bge_dir, BGE, "onnx/model_int8.onnx"),
    ]
    paths = [Path(__file__), DATA / "clauses.jsonl", DATA / "dev.jsonl"]
    paths += [
        p
        for model in models
        for p in (model.directory / model.weights, model.directory / "tokenizer.json")
    ]
    digest = sha256()
    for path in paths:
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
    fingerprint = digest.hexdigest()
    existing = {}
    if args.out.exists():
        if not args.resume:
            parser.error("output already exists, use --resume")
        for line in args.out.read_text().splitlines():
            row = json.loads(line)
            if row["fingerprint"] != fingerprint or row["embedding"] != embedder.model_id:
                parser.error("measurement inputs changed")
            existing[row["model"], row["id"]] = row
    args.out.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(os.environ["COMMERCE_TEST_DATABASE_URL"])
    try:
        with engine.connect() as connection, args.out.open("a", buffering=1) as journal:
            for model in models:
                remaining = [q for q in questions if (model.model_id, q["id"]) not in existing]
                if not remaining:
                    continue
                measure(connection, questions[0], embedder, model)
                for question in remaining:
                    row = measure(connection, question, embedder, model)
                    print(
                        json.dumps(
                            {**row, "fingerprint": fingerprint, "embedding": embedder.model_id}
                        ),
                        file=journal,
                    )
                    print(model.model_id, question["id"], flush=True)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()

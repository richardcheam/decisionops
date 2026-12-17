"""Run the frozen policy retrieval ablation on a disposable, indexed PostgreSQL database."""

import argparse
from collections import defaultdict
from datetime import date
import hashlib
import json
from math import isfinite, log2
import os
from pathlib import Path
import platform
from time import perf_counter

from evals.metrics import quantile
from evals.retrieval.policy_retrieval import read_jsonl
from evals.retrieval.policy_v2_corpus import CORPUS, DATA, ROOT


SPLITS = ("dev", "heldout")
TYPES = (
    "direct",
    "paraphrased",
    "cross_language",
    "multi_clause",
    "version_sensitive",
    "store_specific",
    "distractor_prone",
    "unanswerable",
    "conversational",
)
# The ablation ladder is fixed. Product selection also considers a dev-only calibration arm.
LADDER = {
    "v1_lexical": ("V1 lexical algorithm on v2 corpus", {}),
    "postgres_fts": ("PostgreSQL full-text search", {"mode": "lexical", "min_lexical_terms": 2}),
    "dense": ("Multilingual dense", {"mode": "dense", "min_dense_similarity": 0.40}),
    "headers": (
        "+ contextual headers",
        {"mode": "dense", "headers": True, "min_dense_similarity": 0.40},
    ),
    "hybrid": (
        "Hybrid RRF",
        {"mode": "hybrid", "headers": True, "min_dense_similarity": 0.40, "min_lexical_terms": 2},
    ),
    "reranker": (
        "+ cross-encoder reranker",
        {
            "mode": "hybrid",
            "headers": True,
            "min_dense_similarity": 0.40,
            "min_lexical_terms": 2,
            "rerank": True,
            "min_rerank_score": -3.0,
        },
    ),
    "parent": (
        "+ parent expansion",
        {
            "mode": "hybrid",
            "headers": True,
            "min_dense_similarity": 0.40,
            "min_lexical_terms": 2,
            "rerank": True,
            "min_rerank_score": -3.0,
            "parent": True,
        },
    ),
    "rewrite": (
        "+ conversational query rewrite",
        {
            "mode": "hybrid",
            "headers": True,
            "min_dense_similarity": 0.40,
            "min_lexical_terms": 2,
            "rerank": True,
            "min_rerank_score": -3.0,
            "parent": True,
        },
    ),
    "dense_strict": (
        "Dense with stricter abstention",
        {"mode": "dense", "min_dense_similarity": 0.50},
    ),
}
RESULTS = ROOT / "results/retrieval/m11-policy-retrieval-v2-heldout.jsonl"
DEV_RESULTS = ROOT / "results/retrieval/m11-policy-retrieval-v2-dev.jsonl"
SELECTION = ROOT / "results/retrieval/m11-policy-retrieval-v2-selection.json"


def active_editions(corpus):
    editions = defaultdict(set)
    for row in corpus.values():
        if row["authoritative"]:
            editions[row["store_id"]].add((row["effective_from"], row["version"]))
    return {store: sorted(values) for store, values in editions.items()}


def active_edition(question, editions):
    return max(
        (
            entry
            for entry in editions.get(question["store_id"], ())
            if entry[0] <= question["as_of"]
        ),
        default=None,
    )


def load_benchmark(data=DATA):
    """Validate the static labels independently from the index and its ranking."""
    sources = (data / CORPUS.name, *(data / f"{split}.jsonl" for split in SPLITS))
    digests = [hashlib.sha256(path.read_bytes()).digest() for path in sources]
    fingerprint = hashlib.sha256(b"".join(digests)).hexdigest()
    clauses = read_jsonl(sources[0])
    corpus = {row["clause_id"]: row for row in clauses}
    if len(corpus) != len(clauses):
        raise ValueError("Duplicate stable policy clause IDs")
    editions = active_editions(corpus)
    questions = {split: read_jsonl(path) for split, path in zip(SPLITS, sources[1:], strict=True)}
    ids, queries = set(), set()
    for split, cases in questions.items():
        for row in cases:
            query = " ".join(row["query"].casefold().split())
            if (
                row["id"] in ids
                or query in queries
                or not query
                or not row["id"].startswith(split + "-")
            ):
                raise ValueError(f"Question is empty, reused, or in the wrong split: {row['id']}")
            ids.add(row["id"])
            queries.add(query)
            kind = row["type"]
            required = sum(grade == 2 for grade in row["grades"].values())
            edition = active_edition(row, editions)
            if (
                kind not in TYPES
                or edition is None
                or row["language"] not in {"en", "fr"}
                or bool(row["history"]) != (kind == "conversational")
                or bool(row["grades"]) != (kind != "unanswerable")
                or bool(required) != (kind != "unanswerable")
                or (required > 1) != (kind == "multi_clause")
            ):
                raise ValueError(f"Invalid question scope or targets: {row['id']}")
            for clause_id, grade in row["grades"].items():
                clause = corpus.get(clause_id)
                if (
                    grade not in {1, 2}
                    or not clause
                    or not clause["authoritative"]
                    or (clause["effective_from"], clause["version"]) != edition
                    or clause["store_id"] != row["store_id"]
                    or clause["language"] != row["language"]
                ):
                    raise ValueError(f"Invalid judged clause {clause_id} in {row['id']}")
    return corpus, questions, fingerprint


def citation_matches(citation, clause):
    return (
        all(
            citation.get(field) == clause[field]
            for field in ("clause_id", "text", "store_id", "language", "version", "effective_from")
        )
        and citation.get("href") == f"/api/policies/v2/{clause['clause_id']}"
    )


def _dcg(grades):
    return sum((2**grade - 1) / log2(rank + 1) for rank, grade in enumerate(grades, start=1))


def score_item(question, row, corpus, editions=None):
    grades = question["grades"]
    required = {clause_id for clause_id, grade in grades.items() if grade == 2}
    candidates = list(dict.fromkeys(row["candidates"]))
    labels = [grades.get(clause_id, 0) for clause_id in candidates[:10]]
    first = next((rank for rank, label in enumerate(labels, start=1) if label == 2), None)
    expected_edition = active_edition(
        question, active_editions(corpus) if editions is None else editions
    )
    correct = set()
    wrong_version = 0
    scope_errors = 0
    verified_context = 0
    for citation in row["citations"]:
        clause_id = citation["clause_id"]
        clause = corpus.get(clause_id)
        edition = citation.get("effective_from"), citation.get("version")
        version_error = edition != expected_edition or (
            clause is not None and (clause["effective_from"], clause["version"]) != expected_edition
        )
        wrong_version += version_error
        scope_error = (
            citation.get("store_id") != question["store_id"]
            or citation.get("language") != question["language"]
        )
        scope_errors += scope_error
        if (
            clause
            and not version_error
            and not scope_error
            and citation_matches(citation, clause)
            and clause["authoritative"]
        ):
            if clause_id in grades and citation["text"] in row["answer"]:
                correct.add(clause_id)
            verified_context += bool(
                citation.get("parent_text")
                and citation["parent_text"] == clause.get("parent_text")
                and citation.get("parent_section") == clause.get("parent_section")
            )
    cited = len(row["citations"])
    return {
        "recall_at_5": len(required.intersection(candidates[:5])) / len(required)
        if required
        else None,
        "mrr": (1 / first if first else 0.0) if required else None,
        "ndcg_at_10": _dcg(labels) / _dcg(sorted(grades.values(), reverse=True)[:10])
        if required
        else None,
        "citation_correct": int(
            bool(correct) and required <= correct and cited == len(correct) and not row["refused"]
        )
        if required
        else None,
        "refusal_correct": int(bool(row["refused"]) and not row["citations"])
        if not required
        else None,
        "wrong_version_citations": wrong_version,
        "wrong_scope_citations": scope_errors,
        "support_precision": len(correct) / cited if cited else None,
        "citations": cited,
        "parent_context": verified_context,
        "latency_ms": row["latency_ms"],
        "cost_usd": row["cost_usd"],
    }


def _legacy_baseline(question, query, corpus, editions):
    from decisionops.store.policy_citations import terms
    from decisionops.store.policy_search import PolicyClause

    edition = active_edition(question, editions)
    tokens = set(terms(query))
    ranked = []
    for clause in corpus.values():
        if (
            clause["authoritative"]
            and clause["store_id"] == question["store_id"]
            and clause["language"] == question["language"]
            and (clause["effective_from"], clause["version"]) == edition
        ):
            score = 2 * len(tokens.intersection(terms(clause["title"]))) + len(
                tokens.intersection(terms(clause["text"]))
            )
            if score:
                ranked.append((score, clause["document"], clause["section"], clause))
    ranked.sort(key=lambda result: (-result[0], result[1], result[2]))
    return [
        PolicyClause(
            **{
                **clause,
                "effective_from": date.fromisoformat(clause["effective_from"]),
                "parent_text": None,
                "parent_section": None,
            }
        )
        for *_, clause in ranked[:10]
    ]


def eligible_questions(questions, method):
    return [question for question in questions if method != "rewrite" or question["history"]]


def evaluate_item(connection, question, method, corpus, editions, embedder, reranker):
    from decisionops.chat.policy_answer import policy_answer
    from decisionops.chat.staff_reads import rewrite_policy_query
    from decisionops.store.policy_search import SearchOptions, search_policy

    options = LADDER[method][1]
    started = perf_counter()
    query = question["query"]
    if method == "rewrite":
        query = rewrite_policy_query(query, question["history"][-1])
    if method == "v1_lexical":
        candidates = _legacy_baseline(question, query, corpus, editions)
    else:
        candidates = search_policy(
            connection,
            query,
            store_id=question["store_id"],
            language=question["language"],
            as_of=date.fromisoformat(question["as_of"]),
            options=SearchOptions(**options),
            embedder=embedder,
            reranker=reranker,
            limit=10,
        )
    citations = [clause.citation() for clause in candidates[:2]]
    answer = policy_answer({"citations": citations})["text"]
    return {
        "id": question["id"],
        "method": method,
        "query_used": query,
        "candidates": [clause.clause_id for clause in candidates],
        "citations": citations,
        "answer": answer,
        "refused": answer == "No policy covers this.",
        "latency_ms": round(1000 * (perf_counter() - started), 4),
        "cost_usd": 0.0,
    }


def _read_cpu():
    cpu = Path("/proc/cpuinfo")
    if cpu.exists():
        for line in cpu.read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.partition(":")[2].strip()
    return platform.processor() or platform.machine()


def _observations(path, expected, fingerprint, split, *, complete):
    rows = read_jsonl(path) if path.exists() else []
    seen = set()
    for row in rows:
        key = row["method"], row["id"]
        if (
            key not in expected
            or key in seen
            or row.get("benchmark") != fingerprint
            or row.get("split") != split
            or row.get("options") != LADDER[row["method"]][1]
            or not isfinite(row["latency_ms"])
            or row["latency_ms"] < 0
            or not isfinite(row["cost_usd"])
            or row["cost_usd"] < 0
        ):
            raise ValueError(f"Observation differs from the frozen protocol: {key}")
        seen.add(key)
    if complete and seen != expected:
        raise ValueError(
            f"{split} observations cover {len(seen)} of {len(expected)} required method-question pairs"
        )
    if len({json.dumps(row["environment"], sort_keys=True) for row in rows}) > 1:
        raise ValueError("Observations mix different model or host configurations")
    return rows


def pairs(questions):
    return {(method, q["id"]) for method in LADDER for q in eligible_questions(questions, method)}


def select_configuration(dev_path, corpus, questions, fingerprint):
    """Apply the predeclared latency and citation gates using only dev observations."""
    editions = active_editions(corpus)
    question_by_id = {q["id"]: q for q in questions}
    dev = _observations(dev_path, pairs(questions), fingerprint, "dev", complete=True)
    eligible = []
    diagnostics = {}
    for method, (_, options) in LADDER.items():
        if method in {"v1_lexical", "rewrite"}:
            continue
        points = [
            score_item(question_by_id[row["id"]], row, corpus, editions)
            for row in dev
            if row["method"] == method
        ]
        latency = quantile([point["latency_ms"] for point in points], 0.95)
        budget = 1000 if options.get("rerank") else 300
        versions = sum(
            point["wrong_version_citations"] + point["wrong_scope_citations"] for point in points
        )
        has_expected = [point for point in points if point["ndcg_at_10"] is not None]
        unsupported = [point for point in points if point["refusal_correct"] is not None]
        citation = sum(point["citation_correct"] for point in has_expected) / len(has_expected)
        refusal = sum(point["refusal_correct"] for point in unsupported) / len(unsupported)
        ndcg = sum(point["ndcg_at_10"] for point in has_expected) / len(has_expected)
        diagnostics[method] = {
            "p95_ms": latency,
            "budget_ms": budget,
            "citation_correctness": citation,
            "correct_refusal": refusal,
            "ndcg_at_10": ndcg,
            "scope_errors": versions,
        }
        if latency < budget and versions == 0:
            eligible.append((-(citation + refusal) / 2, -ndcg, latency, method))
    winner = min(eligible)[-1] if eligible else None
    return {
        "benchmark": fingerprint,
        "dev_sha256": hashlib.sha256(dev_path.read_bytes()).hexdigest(),
        "method": winner,
        "options": LADDER[winner][1] if winner else None,
        "diagnostics": diagnostics,
    }


def load_selection(path, fingerprint):
    selection = json.loads(path.read_text(encoding="utf-8"))
    method = selection["method"]
    if selection["benchmark"] != fingerprint or (
        method and selection["options"] != LADDER[method][1]
    ):
        raise ValueError("Selection was frozen for a different protocol")
    return selection


def _run(args, corpus, cases, fingerprint):
    from sqlalchemy import create_engine

    from decisionops.llm.policy_models import PolicyModelSettings

    if args.split == "heldout":
        selection = load_selection(args.selection, fingerprint)
        selection_sha = hashlib.sha256(args.selection.read_bytes()).hexdigest()
        if selection["dev_sha256"] != hashlib.sha256(args.dev_results.read_bytes()).hexdigest():
            raise ValueError("Selection does not match the frozen dev observations")
    else:
        selection_sha = None
    settings = PolicyModelSettings.from_env()
    if settings.embedding_provider != "ollama":
        raise ValueError("This ablation requires a local Ollama embedder")
    embedder, reranker = settings.embedder(), settings.reranker()
    expected = pairs(cases)
    prior = (
        _observations(args.out, expected, fingerprint, args.split, complete=False)
        if args.resume
        else []
    )
    seen = {(row["method"], row["id"]) for row in prior}
    environment = {
        "embedder": embedder.model_id,
        "reranker": reranker.model_id,
        "cpu": _read_cpu(),
        "selection_sha256": selection_sha,
        "device": args.device,
    }
    if any(row["environment"] != environment for row in prior):
        raise ValueError("Resume requires the same host, models, and frozen selection")
    engine = create_engine(os.environ["COMMERCE_TEST_DATABASE_URL"])
    editions = active_editions(corpus)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with (
            engine.begin() as connection,
            args.out.open("a" if args.resume else "w", encoding="utf-8") as stream,
        ):
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            indexed = {
                row.clause_id: (row.embedding_model, row.has_embeddings)
                for row in connection.exec_driver_sql(
                    "SELECT clause_id, embedding_model, "
                    "embedding IS NOT NULL AND contextual_embedding IS NOT NULL AS has_embeddings "
                    "FROM commerce_policy_clauses"
                )
            }
            if indexed.keys() != corpus.keys() or any(
                indexed[clause_id] != (embedder.model_id, True)
                for clause_id, source in corpus.items()
                if source["authoritative"]
            ):
                raise ValueError(
                    "Database does not contain the full frozen corpus with matching embeddings"
                )
            for method, (_, options) in LADDER.items():
                if args.only and method not in args.only:
                    continue
                pending = [
                    q for q in eligible_questions(cases, method) if (method, q["id"]) not in seen
                ]
                if not pending:
                    continue
                # Always warm up on a development question, even for the held-out run.
                warmup = eligible_questions(args.warmup, method)[0]
                evaluate_item(connection, warmup, method, corpus, editions, embedder, reranker)
                print(f"{args.split} {method}: {len(pending)} questions", flush=True)
                for question in pending:
                    row = evaluate_item(
                        connection, question, method, corpus, editions, embedder, reranker
                    )
                    row.update(
                        split=args.split,
                        benchmark=fingerprint,
                        options=options,
                        environment=environment,
                    )
                    stream.write(
                        json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                        + "\n"
                    )
                    stream.flush()
    finally:
        engine.dispose()


def index_benchmark(url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from decisionops.llm.policy_models import PolicyModelSettings
    from decisionops.store.policy_search import index_policy_clauses, load_policy_clauses

    settings = PolicyModelSettings.from_env()
    if settings.embedding_provider != "ollama":
        raise ValueError("The benchmark index uses only local Ollama embeddings")
    engine = create_engine(url)
    clauses = load_policy_clauses()
    embedder = settings.embedder()
    try:
        with engine.begin() as connection:
            migration = Config(str(ROOT / "alembic.ini"))
            migration.attributes["connection"] = connection
            command.upgrade(migration, "head")
            indexed = {
                row.clause_id
                for row in connection.exec_driver_sql(
                    "SELECT clause_id FROM commerce_policy_clauses "
                    "WHERE embedding_model = %s AND embedding IS NOT NULL AND contextual_embedding IS NOT NULL",
                    (embedder.model_id,),
                )
            }
        pending = [clause for clause in clauses if clause.clause_id not in indexed]
        print(f"{len(clauses) - len(pending)}/{len(clauses)} clauses already indexed", flush=True)
        for start in range(0, len(pending), 16):
            batch = pending[start : start + 16]
            with engine.begin() as connection:
                index_policy_clauses(connection, batch, embedder=embedder)
            print(
                f"Indexed {min(start + 16, len(pending))}/{len(pending)} remaining clauses",
                flush=True,
            )
        with engine.begin() as connection:
            connection.exec_driver_sql("ANALYZE commerce_policy_clauses")
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--split", choices=SPLITS, required=True)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--resume", action="store_true")
    run.add_argument("--only", choices=LADDER, nargs="+")
    run.add_argument("--selection", type=Path, default=SELECTION)
    run.add_argument("--dev-results", type=Path, default=DEV_RESULTS)
    run.add_argument("--device", default="local host")
    commands.add_parser("index")
    select = commands.add_parser("select")
    select.add_argument("--dev-results", type=Path, default=DEV_RESULTS)
    select.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    corpus, questions, fingerprint = load_benchmark()
    if args.command == "index":
        url = os.getenv("COMMERCE_TEST_DATABASE_URL")
        if not url:
            parser.error("Set COMMERCE_TEST_DATABASE_URL to a disposable pgvector database")
        index_benchmark(url)
    elif args.command == "run":
        if not os.getenv("COMMERCE_TEST_DATABASE_URL"):
            parser.error(
                "Set COMMERCE_TEST_DATABASE_URL to the indexed, disposable pgvector database"
            )
        args.warmup = questions["dev"]
        _run(args, corpus, questions[args.split], fingerprint)
    else:
        selection = select_configuration(args.dev_results, corpus, questions["dev"], fingerprint)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(selection, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(selection, indent=2))


if __name__ == "__main__":
    main()

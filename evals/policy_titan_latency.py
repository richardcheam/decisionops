"""Measure the Stockholm Bedrock adapter plus disposable PostgreSQL on dev only."""

from argparse import ArgumentParser
from datetime import date
from hashlib import sha256
from math import isfinite
import json
import os
from pathlib import Path
from time import perf_counter

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine

from decisionops.llm.policy_models import BEDROCK_EMBEDDING, BedrockEmbedder, LocalReranker
from decisionops.store.policy_search import (
    SearchOptions,
    index_policy_clauses,
    load_policy_clauses,
    search_policy,
)
from evals.metrics import quantile
from evals.policy_v2_followup import inputs, statistics
from evals.policy_titan_retest import PROTOCOL, RETEST, load_protocol

REGION = "eu-north-1"
CALL_CAP = 760


class MeteredTitan(BedrockEmbedder):
    def __init__(self, ledger, cap=CALL_CAP):
        super().__init__(REGION, BEDROCK_EMBEDDING)
        self.ledger = ledger
        self.cap = cap
        self.attempts = sum(1 for _ in ledger.open()) if ledger.exists() else 0
        self.elapsed = 0

    def embed_query(self, query):
        if self.attempts >= self.cap:
            raise RuntimeError("Titan follow-up invocation cap reached")
        self.attempts += 1
        with self.ledger.open("a") as out:
            print(self.attempts, file=out)
        start = perf_counter()
        values = super().embed_query(query)
        self.elapsed = (perf_counter() - start) * 1000
        return values


def run(output, retest_dir=None, *, index_only=False):
    _, questions = inputs()
    output.parent.mkdir(parents=True, exist_ok=True)
    embedder = MeteredTitan(output.with_suffix(".calls"), 865 if retest_dir else CALL_CAP)
    reranker = None
    signature = None
    if retest_dir:
        protocol = load_protocol(verify_files=True, artifact_dir=retest_dir)
        signature = sha256(PROTOCOL.read_bytes()).hexdigest()
        reranker = LocalReranker(retest_dir, protocol["reranker"])
        questions = [json.loads(line) for line in Path(RETEST).read_text().splitlines()]
    completed = set()
    if output.exists():
        previous = [json.loads(line) for line in output.read_text().splitlines()]
        if any(row.get("protocol") != signature for row in previous):
            raise ValueError("The output journal is for a different protocol")
        completed = {row["id"] for row in previous}
    engine = create_engine(os.environ["COMMERCE_TEST_DATABASE_URL"])
    try:
        with engine.begin() as connection:
            migration = Config("alembic.ini")
            migration.attributes["connection"] = connection
            command.upgrade(migration, "head")
            indexed = set(
                connection.exec_driver_sql(
                    "SELECT clause_id FROM commerce_policy_clauses "
                    "WHERE embedding_model = %s AND embedding IS NOT NULL",
                    (embedder.model_id,),
                ).scalars()
            )
        for clause in load_policy_clauses():
            if clause.clause_id not in indexed:
                with engine.begin() as connection:
                    index_policy_clauses(connection, [clause], embedder=embedder)
        print(f"Index prepared; {embedder.attempts} invocations reserved", flush=True)
        if index_only:
            return
        with engine.connect() as connection, output.open("a", buffering=1) as journal:
            connection.exec_driver_sql("ANALYZE commerce_policy_clauses")
            if reranker:
                embedder.embed_query("Warm up the policy embedding client")
                reranker.score("Warm up the selector", ["Fictional store policy"])
            for question in questions:
                if question["id"] in completed:
                    continue
                start = perf_counter()
                candidates = search_policy(
                    connection,
                    question["query"],
                    store_id=question["store_id"],
                    language=question["language"],
                    as_of=date.fromisoformat(question["as_of"]),
                    options=SearchOptions(mode="dense"),
                    embedder=embedder,
                    limit=protocol["candidates"] if reranker else 10,
                )
                retrieval = (perf_counter() - start) * 1000
                citations = []
                if reranker and candidates:
                    scores = reranker.score(
                        question["query"], [clause.passage(False) for clause in candidates]
                    )
                    if len(scores) != len(candidates) or not all(isfinite(x) for x in scores):
                        raise ValueError("Invalid selector response")
                    ranked = sorted(zip(scores, candidates, strict=True), key=lambda pair: -pair[0])
                    citations = [
                        clause.citation() for score, clause in ranked if score >= protocol["cutoff"]
                    ][: protocol["quote_cap"]]
                elapsed = (perf_counter() - start) * 1000
                print(
                    json.dumps(
                        {
                            "id": question["id"],
                            "region": REGION,
                            "model": embedder.model_id,
                            "embedding_ms": embedder.elapsed,
                            "retrieval_ms": retrieval - embedder.elapsed,
                            **({"protocol": signature, "citations": citations} if reranker else {}),
                            "total_ms": elapsed,
                            "candidates": [clause.clause_id for clause in candidates],
                        }
                    ),
                    file=journal,
                )
                print(question["id"], flush=True)
    finally:
        engine.dispose()


def report(output):
    corpus, questions = inputs()
    dev = {q["id"]: q for q in questions}
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    if sorted(row["id"] for row in rows) != sorted(dev):
        raise ValueError("Incomplete Titan development results")
    for field in ("embedding_ms", "retrieval_ms", "total_ms"):
        values = [row[field] for row in rows]
        print(f"{field}: p50={quantile(values, 0.5):.1f} ms, p95={quantile(values, 0.95):.1f} ms")
    ranking = [
        {"id": row["id"], "dense": {"ids": row["candidates"], "retrieval_ms": row["total_ms"]}}
        for row in rows
    ]
    print(f"n={len(rows)}; unthresholded ranking: {statistics(ranking, corpus, dev, 'dense')}")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--retest-with-minilm", type=Path)
    parser.add_argument("--index-only", action="store_true")
    args = parser.parse_args()
    if args.report:
        report(args.out)
    else:
        run(args.out, args.retest_with_minilm, index_only=args.index_only)

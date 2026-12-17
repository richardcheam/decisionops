import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_fictional_corpus_rebuild_preserves_canonical_loss_clause():
    from evals.retrieval.policy_v2_corpus import build_clauses

    rows = build_clauses()
    stored = (ROOT / "data/policies/v2/clauses.jsonl").read_text(encoding="utf-8")
    assert rows == [json.loads(line) for line in stored.splitlines()]
    assert len(rows) >= 300
    clause = next(row for row in rows if row["clause_id"] == "demo-store.en.v100.replacement.3.2")
    assert "10 units in total per request" in clause["text"]
    assert "three items and €150" in clause["text"]
    assert clause["authoritative"]


def test_frozen_labels_are_disjoint_and_use_in_force_authoritative_sources():
    from evals.retrieval.policy_v2_eval import load_benchmark

    corpus, questions, fingerprint = load_benchmark()
    dev = questions["dev"]
    heldout = questions["heldout"]
    assert 180 <= len(dev) + len(heldout) <= 220
    assert len(heldout) >= 120
    assert len(corpus) >= 300
    assert len(fingerprint) == 64
    assert {q["id"] for q in dev}.isdisjoint(q["id"] for q in heldout)
    assert {q["query"] for q in dev}.isdisjoint(q["query"] for q in heldout)
    assert {q["type"] for q in heldout} == {
        "conversational",
        "cross_language",
        "direct",
        "distractor_prone",
        "multi_clause",
        "paraphrased",
        "store_specific",
        "unanswerable",
        "version_sensitive",
    }


def test_scoring_requires_exact_citations_for_all_supported_parts():
    from evals.retrieval.policy_v2_eval import score_item

    question = {
        "grades": {"a": 2, "b": 2, "c": 1},
        "as_of": "2027-01-03",
        "store_id": "demo-store",
        "language": "en",
    }
    policy = {
        "store_id": "demo-store",
        "language": "en",
        "version": 101,
        "effective_from": "2027-01-01",
        "authoritative": True,
    }
    corpus = {
        name: {**policy, "clause_id": name, "text": name, "href": f"/api/policies/v2/{name}"}
        for name in "abc"
    }
    old = {
        **policy,
        "clause_id": "previous",
        "text": "older rule",
        "version": 100,
        "effective_from": "2024-01-01",
    }
    corpus["previous"] = old
    row = {
        "candidates": ["previous", "a", "c"],
        "citations": [old, corpus["a"]],
        "answer": "older rule\na",
        "refused": False,
        "latency_ms": 10.0,
        "cost_usd": 0.0,
    }
    score = score_item(question, row, corpus)
    assert score["recall_at_5"] == 0.5
    assert score["mrr"] == 0.5
    assert 0 < score["ndcg_at_10"] < 1
    assert score["citation_correct"] == 0
    assert score["support_precision"] == 0.5
    assert score["wrong_version_citations"] == 1
    row["citations"] = [corpus["a"], corpus["b"]]
    row["answer"] = "a\nb"
    assert score_item(question, row, corpus)["citation_correct"] == 1

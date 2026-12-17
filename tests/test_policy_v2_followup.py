from evals.retrieval.policy_v2_followup import inputs, ranking, statistics


def test_gate_keeps_the_dense_order_or_refuses_the_whole_answer():
    row = {
        "dense": {"ids": ["a", "b", "c"], "scores": [-2, 1, -3]},
        "hybrid": {"ids": ["a", "b", "c"], "scores": [-2, 1, -3]},
    }
    assert ranking(row, "rerank") == ["b", "a", "c"]
    assert ranking(row, "rerank", 0) == ["b"]
    assert ranking(row, "gate", 0) == ["a", "b", "c"]
    assert ranking(row, "gate", 2) == []


def test_followup_scores_a_verified_citation_and_an_abstention():
    corpus, dev = inputs()
    supported = next(q for q in dev if len(q["grades"]) == 1)
    unsupported = next(q for q in dev if not q["grades"])
    expected = next(iter(supported["grades"]))
    rows = [
        {
            "id": q["id"],
            "dense": {"ids": [expected], "scores": [i], "retrieval_ms": 3, "scoring_ms": 2},
        }
        for i, q in enumerate((unsupported, supported))
    ]
    stats = statistics(rows, corpus, {q["id"]: q for q in dev}, "gate", 0.5)
    assert stats["citation_correct"] == 1
    assert stats["refusal_correct"] == 1
    assert stats["scope_errors"] == 0
    assert stats["p95_ms"] == 5


def test_dense_selector_scores_only_the_prefix_and_can_refuse():
    dense = {"ids": ["a", "b", "c"], "scores": [-2, 1]}
    assert ranking({"dense": dense}, "dense_select") == ["b", "a"]
    assert ranking({"dense": dense}, "dense_select", 0) == ["b"]
    assert ranking({"dense": dense}, "dense_select", 2) == []

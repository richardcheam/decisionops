from decisionops.chat.policy_answer import policy_answer
from evals.retrieval.policy_titan_retest import load_benchmark, score


def test_partial_required_citation_can_earn_lenient_credit():
    corpus, splits, _ = load_benchmark()
    question = next(q for q in splits["heldout"] if sum(v == 2 for v in q["grades"].values()) > 1)
    required = [cid for cid, grade in question["grades"].items() if grade == 2]

    def citation(cid):
        return {**corpus[cid], "href": f"/api/policies/v2/{cid}"}

    citations = [citation(cid) for cid in required[:1]]
    row = {
        "id": question["id"],
        "citations": citations,
        "candidates": required,
        "answer": policy_answer({"citations": citations})["text"],
        "refused": False,
        "latency_ms": 100,
        "cost_usd": 0,
    }
    assert score([row], [question], corpus) == (0, 1, 0, 0, 100)
    citations[0] = {**citations[0], "version": -1}
    assert score([row], [question], corpus) == (0, 0, 0, 1, 100)

"""Score the frozen Titan retest without modifying the original held-out rows."""

from hashlib import sha256
import json
from pathlib import Path

from decisionops.chat.policy_answer import policy_answer
from evals.metrics import quantile
from evals.retrieval.policy_v2_eval import (
    ROOT,
    active_edition,
    active_editions,
    citation_matches,
    load_benchmark,
    score_item,
)

PROTOCOL = ROOT / "data/policies/v2/titan-retest.json"
RETEST = ROOT / "data/policies/v2/heldout.jsonl"
OBSERVATIONS = "results/retrieval/m11-policy-titan-selector-heldout.jsonl"


def load_protocol(*, verify_files=False, artifact_dir=None):
    contract = json.loads(PROTOCOL.read_text())
    if verify_files:
        for directory, files in (
            (ROOT, contract["input_sha256"]),
            (artifact_dir, contract["artifact_sha256"]),
        ):
            for name, digest in files.items():
                path = directory / name
                if not path.exists() and name.startswith("results/"):
                    # The frozen manifest names a result where it was when it was written; results now live in results/<area>/.
                    path = directory / "results/retrieval" / Path(name).name
                if sha256(path.read_bytes()).hexdigest() != digest:
                    raise ValueError(f"Frozen retest input changed: {name}")
    return contract


def score(rows, questions, corpus):
    by_id = {question["id"]: question for question in questions}
    if sorted(row["id"] for row in rows) != sorted(by_id):
        raise ValueError("Incomplete or duplicated retest records")
    editions = active_editions(corpus)
    exact = lenient = refusals = scope = 0
    for row in rows:
        question = by_id[row["id"]]
        point = score_item(question, row, corpus, editions)
        exact += point["citation_correct"] or 0
        refusals += point["refusal_correct"] or 0
        scope += point["wrong_scope_citations"] + point["wrong_version_citations"]
        required = {cid for cid, grade in question["grades"].items() if grade == 2}
        citations = row["citations"]
        expected = active_edition(question, editions)
        cited = {citation["clause_id"] for citation in citations}
        lenient += bool(required & cited) and all(
            (clause := corpus.get(citation["clause_id"])) is not None
            and clause["authoritative"]
            and citation["clause_id"] in question["grades"]
            and (clause["effective_from"], clause["version"]) == expected
            and clause["store_id"] == question["store_id"]
            and clause["language"] == question["language"]
            and citation_matches(citation, clause)
            for citation in citations
        )

    return exact, lenient, refusals, scope, quantile([r["latency_ms"] for r in rows], 0.95)


def render_retest(root=ROOT):
    output = root / OBSERVATIONS
    if not output.is_file():
        return ""
    corpus, splits, _ = load_benchmark()
    questions = splits["heldout"]
    answerable = sum(bool(q["grades"]) for q in questions)
    unsupported = len(questions) - answerable
    beyond_cap = sum(sum(grade == 2 for grade in q["grades"].values()) > 2 for q in questions)
    too_many_dev = sum(sum(g == 2 for g in q["grades"].values()) > 2 for q in splits["dev"])
    contract = load_protocol()
    fts = [
        row
        for row in map(
            json.loads,
            (root / "results/retrieval/m11-policy-retrieval-v2-heldout.jsonl")
            .read_text()
            .splitlines(),
        )
        if row.get("method") == "postgres_fts"
    ]
    titan = []
    digest = sha256(PROTOCOL.read_bytes()).hexdigest()
    for row in map(json.loads, output.read_text().splitlines()):
        if row["protocol"] != digest:
            raise ValueError("Retest row has a mismatched protocol")
        citations = row["citations"]
        titan.append(
            {
                **row,
                "latency_ms": row["total_ms"],
                "cost_usd": 0.0,
                "refused": not citations,
                "answer": policy_answer({"citations": citations})["text"],
            }
        )
    base = score(fts, questions, corpus)
    new = score(titan, questions, corpus)
    gates = [
        (new[0] > base[0], "exact citations"),
        (new[1] > base[1], "lenient citations"),
        (new[2] > base[2], "correct refusals"),
        (new[3] == 0, "zero wrong-scope/version citations"),
        (new[4] <= contract["latency_budget_ms"], "300 ms retrieval p95"),
    ]
    missed = [label for passed, label in gates if not passed]
    decision = (
        "Keep full-text as the product default. Titan missed: " + ", ".join(missed) + "."
        if missed
        else "Titan passed the registered promotion criteria. The product now prefers the frozen Titan and MiniLM path, with full-text fallback when the models or matching index are unavailable."
    )
    lines = [
        "\n#### Titan and MiniLM independent retest (selected on dev after the first held-out run)",
        "",
        f"Under the two-quote cap, {beyond_cap}/{answerable} answerable held-out questions and "
        f"{too_many_dev}/40 answerable dev questions require more than two clauses. The held-out "
        f"exact-citation ceiling is {answerable - beyond_cap}/{answerable}. Lenient credit requires "
        "at least one required clause and all citations verified and relevant. The previous "
        "held-out results and selections are unchanged.",
        "",
        f"Titan ranked the top five with no cosine floor. MiniLM selected up to two after the "
        f"frozen dev cutoff of {contract['cutoff']:.8f}. Time includes the live Stockholm embedding call, "
        "local PostgreSQL retrieval and local CPU reranking in a single request. It excludes the web app "
        "and a network hop to a hosted database.",
        "",
        "| Arm | Exact citations | Lenient citations | Correct refusals | Scope/version errors | p95 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, (exact, lenient, refusals, scope, p95) in (
        ("Full-text, original records", base),
        ("Titan + MiniLM, frozen cutoff", new),
    ):
        lines.append(
            f"| {label} | {exact}/{answerable} | {lenient}/{answerable} | "
            f"{refusals}/{unsupported} | {scope} | {p95:.1f} ms |"
        )
    return "\n".join(lines + ["", decision, ""])

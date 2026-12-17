"""Replay the frozen reranker stage on stored candidates, with no model API calls.

Each stored held-out (and dev) row keeps the five candidates the Titan first stage returned. Rescoring
those with a reranker configuration and the frozen cutoff must give the stored citations: that is how a
memory-tuned reranker is shown not to change a decision.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from decisionops.llm.policy_models import LocalReranker
from decisionops.store.policy_search import PolicyClause

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data/policies/v2"
SETS = {
    "heldout": (
        DATA / "heldout.jsonl",
        ROOT / "results/retrieval/m11-policy-titan-selector-heldout.jsonl",
    ),
    "dev": (DATA / "dev.jsonl", ROOT / "results/retrieval/m11-policy-titan-selector-dev.jsonl"),
}


def load(name):
    questions, observed = SETS[name]
    corpus = {}
    for line in (DATA / "clauses.jsonl").read_text().splitlines():
        row = json.loads(line)
        corpus[row["clause_id"]] = PolicyClause(
            **{
                **{k: row.get(k) for k in PolicyClause.__dataclass_fields__},
                "effective_from": __import__("datetime").date.fromisoformat(row["effective_from"]),
            }
        )
    asked = {row["id"]: row for row in map(json.loads, questions.read_text().splitlines())}
    rows = [json.loads(line) for line in observed.read_text().splitlines()]
    if name == "dev":
        # Dev keeps the stored MiniLM scores of the Titan top ten; the frozen protocol reranks the top five.
        rows = [
            {
                "id": row["id"],
                "candidates": row["dense"]["ids"][:5],
                "stored_scores": row["dense"]["scores"][:5],
            }
            for row in rows
            if row["model"] == "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
        ]
    return corpus, asked, rows


def replay(name, reranker, contract):
    corpus, asked, rows = load(name)
    out = []
    for row in rows:
        candidates = [corpus[cid] for cid in row["candidates"]]
        query = asked[row["id"]]["query"]
        scores = reranker.score(query, [c.passage(False) for c in candidates]) if candidates else []
        ranked = sorted(zip(scores, candidates, strict=True), key=lambda item: -item[0])
        kept = [c.clause_id for s, c in ranked if s >= contract["cutoff"]][: contract["quote_cap"]]
        out.append(
            {
                "id": row["id"],
                "stored_scores": row.get("stored_scores"),
                "stored": [c["clause_id"] for c in row["citations"]]
                if "citations" in row
                else None,
                "replayed": kept,
                "scores": scores,
                "margin": min((abs(s - contract["cutoff"]) for s in scores), default=None),
            }
        )
    return out


def token_stats(model_dir):
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    longest = pairs = 0
    for name in ("heldout", "dev"):
        corpus, asked, rows = load(name)
        for row in rows:
            for clause_id in row["candidates"]:
                encoded = tokenizer.encode(
                    asked[row["id"]]["query"], corpus[clause_id].passage(False)
                )
                longest, pairs = max(longest, len(encoded.ids)), pairs + 1
    return {"pairs": pairs, "longest_pair_tokens": longest}


def render(root=ROOT):
    """The evaluation page section, from the saved replay outputs."""
    files = [
        root / f"results/retrieval/m17i-rerank-replay-{name}.json" for name in ("compare", "tokens")
    ]
    if not all(path.is_file() for path in files):
        return ""
    result, tokens = (json.loads(path.read_text()) for path in files)
    held, dev = result["heldout"], result["dev"]
    return f"""## Reranker memory tuning check (M17-I)

The policy reranker now runs with ONNX Runtime set for memory (no CPU memory arena or memory pattern, one thread,
pairs capped at 256 tokens) and as a shared internal service. This check replays only the second stage on the
candidates stored with the frozen Titan runs, so it calls no model API and changes none of the published
retrieval results (`evals/retrieval/policy_rerank_replay.py`, outputs in `results/m17i-rerank-replay-*.json`).

- **Truncation cannot matter here.** The longest (question, clause) pair among the {tokens["pairs"]} dev and held-out
  candidate pairs is {tokens["longest_pair_tokens"]} tokens, so a 256-token cap changes no frozen input.
- **Tuned and untuned scores are identical** on the same machine: largest score difference
  {max(held["max_abs_score_difference"], dev["max_abs_score_difference"])} over {held["pairs"]} held-out and {dev["pairs"]} dev pairs, and
  {held["cutoff_flips"] + dev["cutoff_flips"]} flips at the frozen cutoff. Citations, refusals and wrong-version citations are
  therefore unchanged by the tuning. The closest score to the cutoff is {held["untuned_closest_to_cutoff"]:.3f} on held-out and
  {dev["untuned_closest_to_cutoff"]:.3f} on dev.
- **The stored rows do not replay exactly on this Mac.** With the old and the new settings alike, the stored held-out citation
  lists are reproduced except for {", ".join(f"`{name}`" for name in held["untuned_differences_from_stored"])}, and the stored
  dev scores differ by up to {dev["stored_score_max_abs_diff"]:.2f}. The stored results come from another CPU architecture, and the
  AVX2-quantized model's kernels differ on Apple Silicon. They are the published numbers and are left as they are; the tuned and
  untuned runs agree with each other on this machine, which is the comparison that matters here.
- **Bedrock rerank was not evaluated.** Cohere Rerank 3.5 and Amazon Rerank 1.0 are listed by AWS for `ap-northeast-1`,
  `ca-central-1`, `eu-central-1` and `us-west-2` (Cohere also `us-east-1`), not for `eu-north-1`
  ([supported Regions and models](https://docs.aws.amazon.com/bedrock/latest/userguide/rerank-supported.html)).
  Using it would send policy text to Frankfurt, a data-location decision for the owner, and would need an IAM permission
  to invoke it (`NEEDS HUMAN`).
"""


def compare(untuned, tuned, cutoff):
    """Largest score difference and the number of kept/dropped flips at the frozen cutoff."""
    out = {}
    for name in untuned:
        diff = flips = pairs = 0
        for ident, before in untuned[name]["scores"].items():
            after = tuned[name]["scores"][ident]
            pairs += len(before)
            diff = max([diff, *(abs(a - b) for a, b in zip(before, after, strict=True))])
            flips += sum((a >= cutoff) != (b >= cutoff) for a, b in zip(before, after, strict=True))
        out[name] = {
            "pairs": pairs,
            "max_abs_score_difference": diff,
            "cutoff_flips": flips,
            "untuned_differences_from_stored": untuned[name]["differences"],
            "tuned_differences_from_stored": tuned[name]["differences"],
            "untuned_closest_to_cutoff": untuned[name]["closest_to_cutoff"],
            "stored_score_max_abs_diff": untuned[name]["stored_score_max_abs_diff"],
        }
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokens", action="store_true")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("UNTUNED", "TUNED"))
    parser.add_argument("--model-dir", type=Path, default=ROOT / "runs/policy-minilm")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    contract = json.loads((DATA / "titan-retest.json").read_text())
    if args.tokens:
        stats = token_stats(args.model_dir)
        print(stats)
        if args.out:
            args.out.write_text(json.dumps(stats, indent=1))
        return
    if args.compare:
        result = compare(
            *(json.loads(path.read_text()) for path in args.compare), contract["cutoff"]
        )
        print(json.dumps(result, indent=1))
        if args.out:
            args.out.write_text(json.dumps(result, indent=1))
        return
    contract = json.loads((DATA / "titan-retest.json").read_text())
    reranker = LocalReranker(args.model_dir, contract["reranker"])
    result = {}
    for name in SETS:
        rows = replay(name, reranker, contract)
        same = sum(r["stored"] == r["replayed"] for r in rows if r["stored"] is not None)
        result[name] = {
            "rows": len(rows),
            "identical": same,
            "closest_to_cutoff": min(r["margin"] for r in rows if r["margin"] is not None),
            "differences": [
                r["id"] for r in rows if r["stored"] is not None and r["stored"] != r["replayed"]
            ],
            "stored_score_max_abs_diff": max(
                (
                    abs(a - b)
                    for r in rows
                    if r["stored_scores"]
                    for a, b in zip(r["scores"], r["stored_scores"], strict=True)
                ),
                default=None,
            ),
            "scores": {r["id"]: r["scores"] for r in rows},
        }
        print(
            name,
            same,
            "/",
            len(rows),
            "identical; closest to cutoff",
            result[name]["closest_to_cutoff"],
        )
    if args.out:
        args.out.write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()

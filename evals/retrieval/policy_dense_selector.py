"""Replay dense dev candidates through the same local citation selectors."""

import argparse
import hashlib
import json
from math import isfinite
from pathlib import Path
from time import perf_counter

from evals.retrieval.policy_v2_followup import BGE, FROZEN, ROOT, inputs, select, statistics

TITAN = "results/retrieval/m11-policy-titan-latency-dev.jsonl"
REPLAY = "results/retrieval/m11-policy-titan-selector-dev.jsonl"
MINILM = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"


def read_rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def run(output, minilm, bge):
    from decisionops.llm.policy_models import LocalReranker

    corpus, questions = inputs()
    ranked = {row["id"]: row for row in read_rows(ROOT / TITAN)}
    models = [
        LocalReranker(minilm),
        LocalReranker(bge, BGE, "onnx/model_int8.onnx"),
    ]
    signature = hashlib.sha256((ROOT / TITAN).read_bytes()).hexdigest()
    prior = read_rows(output) if output.is_file() else []
    if any(row["titan_sha256"] != signature for row in prior):
        raise ValueError("Titan input changed since the previous run")
    completed = {(row["model"], row["id"]) for row in prior}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", buffering=1) as journal:
        for model in models:
            model.score("Warm up the selector", ["Fictional store policy"])
            for question in questions:
                ident = question["id"]
                if (model.model_id, ident) in completed:
                    continue
                row = ranked[ident]
                ids = row["candidates"][:5]
                passages = [f"{corpus[cid]['title']}\n{corpus[cid]['text']}" for cid in ids]
                start = perf_counter()
                scores = model.score(question["query"], passages) if ids else []
                duration = (perf_counter() - start) * 1000
                if len(scores) != len(ids) or not all(isfinite(x) for x in scores):
                    raise ValueError("Invalid citation-selector scores")
                print(
                    json.dumps(
                        {
                            "id": ident,
                            "model": model.model_id,
                            "titan_sha256": signature,
                            "dense": {
                                "ids": row["candidates"],
                                "scores": scores,
                                "retrieval_ms": row["total_ms"],
                                "scoring_ms": duration,
                            },
                        }
                    ),
                    file=journal,
                )
                print(model.model_id, ident, flush=True)


def render_selector(root):
    path = root / REPLAY
    if not path.is_file():
        return ""
    corpus, questions = inputs()
    dev = {q["id"]: q for q in questions}
    lines = [
        "\n#### Dense citation selector (added after the first held-out run)",
        "",
        "Both cross-encoders score the first five dense hits. The selector ranks those hits "
        "and cites up to two passages. With the gate enabled, it drops passages below the "
        "dev-selected cutoff and refuses if nothing passes. Each embedding and reranker pair "
        "has its own relevance cutoff. No Titan cosine cutoff was used. The Qwen candidate "
        "pool retains the original follow-up’s Qwen-only 0.40 cosine floor.",
        "",
        "| Embedding | Reranker | Arm | Cutoff | Exact citations | Correct refusals | Scope/version errors | p95 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for embedding, source in (
        ("Qwen3", root / FROZEN.relative_to(ROOT)),
        ("Titan V2", path),
    ):
        rows = read_rows(source)
        for model in (MINILM, BGE):
            measured = [row for row in rows if row["model"] == model]
            if sorted(row["id"] for row in measured) != sorted(dev):
                raise ValueError(f"Incomplete development panel for {embedding} / {model}")
            threshold = select(measured, corpus, dev, "dense_select")
            for label, cutoff in (("Select citations", None), ("Select + refuse", threshold)):
                result = statistics(measured, corpus, dev, "dense_select", cutoff)
                shown = "—" if cutoff is None else f"{cutoff:.6g}"
                lines.append(
                    f"| {embedding} | {model} | {label} | {shown} | "
                    f"{round(result['citation_correct'] * 40)}/40 | "
                    f"{round(result['refusal_correct'] * 5)}/5 | {result['scope_errors']} | "
                    f"{result['p95_ms']:.0f} ms |"
                )
    return "\n".join(
        lines
        + [
            "",
            "Titan totals add each saved Stockholm embedding-plus-PostgreSQL timing to "
            "the CPU reranker time measured on the same question. The replay used two pinned "
            "CPU cores while serial tests ran on the same host. These estimates cover sequential "
            "retrieval latency with a local reranker. The hosted app and a hosted reranker "
            "remain unmeasured. The gate results are calibrated on the same dev questions "
            "used for scoring, including only five unsupported questions.",
            "",
            "The dev comparison nominated Titan with MiniLM for "
            "an independent retest. Its estimated p95 fits the 300 ms budget, and it gives "
            "exact citations for only 13 of 40 answerable dev questions. BGE gains five "
            "exact citations at a p95 above one second. The five successful refusals per "
            "gated variant are in-sample, so they cannot establish refusal reliability.",
            "",
        ]
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--minilm-dir", type=Path, required=True)
    parser.add_argument("--bge-dir", type=Path, required=True)
    args = parser.parse_args()
    run(args.out, args.minilm_dir, args.bge_dir)

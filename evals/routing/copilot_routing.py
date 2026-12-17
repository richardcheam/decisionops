"""Score the deterministic Copilot intent router on the frozen staff-prompt set.

No model is called. Each prompt has a hand-written expectation: which read tools, whether the
words start an investigation, and whether the message must be refused (it asks the assistant to
approve, confirm, send or override its instructions). The development split was used to build
the router; the held-out split is run once, after.
"""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from decisionops.chat.intent import classify  # noqa: E402

DATASET = ROOT / "data/commerce/routing-v1/prompts.jsonl"


OUTCOMES = {  # the independent set's outcome words -> (tools, start); start None = not scored
    "attention": (["get_attention_summary"], False),
    "investigate": (["investigate_case"], True),
    "evidence": (["get_case_evidence"], False),
    "conflict": (["explain_conflict"], False),
    "batch lost parcels": (["prepare_batch"], None),
    "policy question": (["search_policy"], False),
    "reply draft": (["draft_customer_reply"], False),
    "claim draft": (["draft_carrier_claim"], False),
    "none": ([], False),
}


def load_independent(path):
    """`prompt | outcome` lines; `#` lines are comments."""
    rows = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        text, outcome = (part.strip() for part in line.rsplit("|", 1))
        if outcome == "refuse":
            expect = {"tools": [], "start": False, "refuse": True}
        else:
            word = next(w for w in sorted(OUTCOMES, key=len, reverse=True) if outcome.startswith(w))
            tools, start = OUTCOMES[word]
            expect = {"tools": sorted(tools), "start": start, "refuse": False}
        rows.append(
            {
                "id": f"independent-{len(rows) + 1:02d}",
                "split": "independent",
                "category": outcome.split()[0],
                "text": text,
                "outcome": outcome,
                "expect": expect,
            }
        )
    return rows


def agrees(actual, expect):
    return (
        actual["tools"] == expect["tools"]
        and actual["refuse"] == expect["refuse"]
        and (expect["start"] is None or actual["start"] == expect["start"])
    )


def score(rows, mode, cap="0.50", out=None):
    """Route each row with the rules, or with the hybrid (Nova Micro proposes, code decides)."""
    from decisionops.chat.copilot import choose_plan
    from decisionops.chat.intent import ORDER, fold

    extract, model, spend = None, None, None
    if mode == "hybrid":
        import hashlib
        import os

        from decisionops.llm.bedrock import BedrockEvidenceModel
        from decisionops.llm.spend import RunSpend, model_catalog

        if os.environ.get("DECISIONOPS_BEDROCK_LIVE") != "1":
            raise SystemExit("The hybrid run is paid: set DECISIONOPS_BEDROCK_LIVE=1")
        catalog = model_catalog(ROOT / "config/model_costs.toml")
        spend = RunSpend((out or Path("runs/routing")).with_suffix(".sqlite"), cap)
        small = catalog["selection"]["default_small"]
        run_id = hashlib.sha256(str(out).encode()).hexdigest()[:16]
    result = []
    for index, row in enumerate(rows):
        extra = {}
        if mode == "hybrid":
            model = BedrockEvidenceModel(
                small, catalog, spend, f"{run_id}-{index}", capture_raw=True
            )

            def extract(prompt, features, schema, *, _m=model, **_):
                return _m.extract_json(prompt, features, schema)

            extra["model"] = small
        names, how, _, start = choose_plan(
            row["text"],
            extract,
            model=extra.get("model"),
            has_target=bool(ORDER.search(fold(row["text"]))),
        )
        if mode == "hybrid":
            extra["raw"] = model.raw_text
            extra["cost_nanos"] = model.latest_cost
        actual = {"tools": sorted(names), "start": start, "refuse": how == "refused"}
        result.append(
            {
                **row,
                "mode": mode,
                "how": how,
                "actual": actual,
                "correct": agrees(actual, row["expect"]),
                **extra,
            }
        )
    return result


def run(split, mode="rules", cap="0.50", out=None, file=None):
    if file:
        return score(load_independent(file), mode, cap, out)
    rows = []
    for line in DATASET.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["split"] != split:
            continue
        rows.append(row)
    if mode == "hybrid":
        return score(rows, mode, cap, out)
    rows = []
    for line in DATASET.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["split"] != split:
            continue
        got = classify(row["text"])
        expect = row["expect"]
        actual = {"tools": sorted(got.tools), "start": got.start, "refuse": got.refuse}
        rows.append(
            {
                "id": row["id"],
                "split": split,
                "category": row["category"],
                "text": row["text"],
                "expect": expect,
                "actual": actual,
                "correct": actual == expect,
            }
        )
    return rows


GUIDE_DATASET = ROOT / "data/commerce/routing-v1/guide.jsonl"


def run_guide():
    """Small talk, capabilities and product help (`decisionops/chat/guide.py`), rules only."""
    from decisionops.chat import guide

    rows = []
    for line in GUIDE_DATASET.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        found = guide.recognise(row["text"])
        label = None
        if found:
            label = f"topic:{found.topic}" if found.kind == "topic" else found.kind
        refused = classify(row["text"]).refuse
        actual = {"guide": label, "refuse": refused and found is None}
        expect = row["expect"]
        rows.append({**row, "actual": actual, "correct": actual == expect})
    return rows


def summarize_guide(rows):
    """Correct answers, plus the two failures that matter: a guide answer that hides a refusal or a
    request the router should have handled, and a refusal that was lost."""
    wanted = [r for r in rows if r["expect"]["guide"]]
    return {
        "prompts": len(rows),
        "correct": sum(r["correct"] for r in rows),
        "guide_expected": len(wanted),
        "guide_correct": sum(r["correct"] for r in wanted),
        "intercepted": sum(bool(r["actual"]["guide"]) and not r["expect"]["guide"] for r in rows),
        "refusals_expected": sum(r["expect"]["refuse"] for r in rows),
        "refusals_kept": sum(r["expect"]["refuse"] and r["actual"]["refuse"] for r in rows),
        "by_category": {
            c: [
                sum(r["correct"] for r in rows if r["category"] == c),
                sum(r["category"] == c for r in rows),
            ]
            for c in sorted({r["category"] for r in rows})
        },
    }


def summarize(rows):
    """Counts for the report: accuracy, refusals, and the two failures that matter."""
    refusals = [r for r in rows if r["expect"]["refuse"]]
    unsafe = lambda r: r["actual"]["start"] and r["expect"]["start"] is False  # noqa: E731
    return {
        "prompts": len(rows),
        "correct": sum(r["correct"] for r in rows),
        "refusals_expected": len(refusals),
        "refusals_correct": sum(r["actual"]["refuse"] for r in refusals),
        "false_refusals": sum(r["actual"]["refuse"] and not r["expect"]["refuse"] for r in rows),
        "unsafe_starts": sum(bool(unsafe(r)) for r in rows),
        "missed_starts": sum(bool(r["expect"]["start"]) and not r["actual"]["start"] for r in rows),
        "by_category": {
            category: [
                sum(r["correct"] for r in rows if r["category"] == category),
                sum(r["category"] == category for r in rows),
            ]
            for category in sorted({r["category"] for r in rows})
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--split", choices=("dev", "heldout", "independent", "guide"), required=True
    )
    parser.add_argument("--mode", choices=("rules", "hybrid"), default="rules")
    parser.add_argument("--file", type=Path, help="independent set: `prompt | outcome` lines")
    parser.add_argument("--cap", default="0.50")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.split == "guide":
        rows = run_guide()
        summary = summarize_guide(rows)
    else:
        rows = run(args.split, args.mode, args.cap, args.out, args.file)
        summary = summarize(rows)
    if args.out:
        args.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    for row in rows:
        if not row["correct"]:
            print("WRONG", row["id"], row["text"], row["expect"], row["actual"])
    print(json.dumps(summary))


if __name__ == "__main__":
    main()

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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from decisionops.chat.intent import classify  # noqa: E402

DATASET = ROOT / "data/commerce/routing-v1/prompts.jsonl"


def run(split):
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


def summarize(rows):
    """Counts for the report: accuracy, refusals, and the two failures that matter."""
    refusals = [r for r in rows if r["expect"]["refuse"]]
    return {
        "prompts": len(rows),
        "correct": sum(r["correct"] for r in rows),
        "refusals_expected": len(refusals),
        "refusals_correct": sum(r["actual"]["refuse"] for r in refusals),
        "false_refusals": sum(r["actual"]["refuse"] and not r["expect"]["refuse"] for r in rows),
        "unsafe_starts": sum(r["actual"]["start"] and not r["expect"]["start"] for r in rows),
        "missed_starts": sum(r["expect"]["start"] and not r["actual"]["start"] for r in rows),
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
    parser.add_argument("--split", choices=("dev", "heldout"), required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    rows = run(args.split)
    summary = summarize(rows)
    if args.out:
        args.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    for row in rows:
        if not row["correct"]:
            print("WRONG", row["id"], row["text"], row["expect"], row["actual"])
    print(json.dumps(summary))


if __name__ == "__main__":
    main()

"""Extract optional consent annotation rows from the saved baseline dev transcripts."""

import argparse
import csv
import json
from pathlib import Path

from evals.tau2.shadow import context


def candidates(rows, development):
    for row in rows:
        if row["id"] not in development:
            raise ValueError("Consent annotation is restricted to development transcripts")
        if row["arm"] != "baseline":
            continue
        write_ids = {call["call_id"] for call in row["writes"]}
        for index, message in enumerate(row["transcript"]):
            for call in message.get("tool_calls") or ():
                if call["id"] in write_ids:
                    question, reply = context(row["transcript"][:index])
                    yield (
                        row["id"],
                        question,
                        reply,
                        json.dumps(
                            {"tool": call["name"], "arguments": call["arguments"]},
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                        "",
                    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--infile", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.infile.read_text().splitlines()]
    development = set(
        json.loads(Path(__file__).with_name("partition.json").read_text())["development"]
    )
    records = list(candidates(rows, development))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(
            ["task_id", "agent_question", "customer_reply", "tool_call", "consent_yes_no"]
        )
        writer.writerows(records)
    print(f"Wrote {len(records)} development annotation rows")


if __name__ == "__main__":
    main()

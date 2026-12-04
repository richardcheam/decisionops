"""Extract optional consent annotation rows from the saved baseline dev transcripts."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import tomllib

from evals.tau2.shadow import AFFIRM, consented, context, expected_write
from evals.tau2.shadow_report import FAMILIES


def write_contexts(rows, development):
    for row in rows:
        if row["id"] not in development:
            raise ValueError("Consent annotation is restricted to development transcripts")
        if row["arm"] != "baseline":
            continue
        audit = {call["call_id"]: call for call in row["writes"]}
        for index, message in enumerate(row["transcript"]):
            for call in message.get("tool_calls") or ():
                if call["id"] in audit:
                    question, reply = context(row["transcript"][:index])
                    yield row["id"], question, reply, call, audit[call["id"]]


def candidates(contexts):
    for task_id, question, reply, call, _ in contexts:
        yield (
            task_id,
            question,
            reply,
            json.dumps(
                {"tool": call["name"], "arguments": call["arguments"]},
                ensure_ascii=False,
                sort_keys=True,
            ),
            "",
        )


def v2_rescore(contexts, actions):
    for task_id, question, reply, call, audit in contexts:
        name, args = call["name"], call["arguments"]
        reasons = sorted(FAMILIES["structural"].intersection(audit["reasons"]))
        if not consented(name, args, question, reply):
            reasons.append("consent_unverified")
        yield {
            "id": task_id,
            "affirmation_present": bool(AFFIRM.search(reply)),
            "writes": [
                {
                    "expected": expected_write(name, args, actions[task_id]),
                    "shadow": {"reasons": reasons},
                }
            ],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--infile", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tasks", type=Path, help="Pinned retail tasks.json for a v2 re-score")
    parser.add_argument(
        "--score-out", type=Path, help="Output JSONL containing labels and flags only"
    )
    args = parser.parse_args()
    if bool(args.tasks) != bool(args.score_out):
        parser.error("--tasks and --score-out must be provided together")
    rows = [json.loads(line) for line in args.infile.read_text().splitlines()]
    development = set(
        json.loads(Path(__file__).with_name("partition.json").read_text())["development"]
    )
    contexts = list(write_contexts(rows, development))
    records = list(candidates(contexts))
    if args.tasks:
        protocol = tomllib.loads(Path(__file__).with_name("protocol.toml").read_text())
        data = args.tasks.read_bytes()
        if sha256(data).hexdigest() != protocol["retail_sha256"]["tasks.json"]:
            raise ValueError("Pinned retail task file changed")
        actions = {
            str(task["id"]): task["evaluation_criteria"]["actions"] or []
            for task in json.loads(data)
            if str(task["id"]) in development
        }
        with args.score_out.open("x", encoding="utf-8") as output:
            for record in v2_rescore(contexts, actions):
                output.write(json.dumps(record) + "\n")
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

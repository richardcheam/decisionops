"""Publish frozen fictional data and optionally replay saved scores in local Langfuse."""

import argparse
import json
from pathlib import Path

from evals.attachments import fixture_sources, resolve
from evals.draft_review import local_client
from evals.metrics import exact
from evals.run import load_split


def sync_split(client, split):
    rows, digest = load_split(split)
    name = f"decisionops/m6-{split}-{digest[:8]}"
    client.create_dataset(
        name=name,
        description="Frozen fictional delivery setups",
        metadata={"sha256": digest, "examples": len(rows)},
    )
    sources = fixture_sources()
    for row in rows:
        client.create_dataset_item(
            dataset_name=name,
            id=f"m6-{split}-{row['id']}",
            input={
                "setup": row["setup"],
                "report": row["report"],
                "attachment": resolve(row, sources),
            },
            expected_output=row["expected"],
            metadata={"claim": row["setup"]["claim"]},
        )
    return name, len(rows)


def replay_experiment(client, dataset_name, rows, trial):
    from langfuse.experiment import Evaluation

    cases = {f"m6-{row['study_split']}-{row['id']}": row for row in rows if row["trial"] == trial}
    if not cases:
        raise ValueError("No matching saved trials")
    dataset = client.get_dataset(dataset_name)
    items = [item for item in dataset.items if item.id in cases]
    if len(items) != len(cases):
        raise ValueError("Saved comparison and uploaded dataset differ")

    def saved_task(*, item, **kwargs):
        return cases[item.id]["actual"]

    def evaluate(*, output, expected_output, **kwargs):
        return Evaluation(
            name="exact_end_state",
            value=float(exact({"actual": output, "expected": expected_output})),
        )

    print(
        f"Expected trace volume: {len(items)} traces, local only. Replaying saved outcomes.",
        flush=True,
    )
    label = rows[0]["config"]
    # The recorded scores retain their own case/trial identity and can be verified without Langfuse.
    result = client.run_experiment(
        name=f"DecisionOps m6 {label} trial {trial}",
        description="Replay of frozen PostgreSQL outcomes",
        data=items,
        task=saved_task,
        evaluators=[evaluate],
        max_concurrency=1,
    )
    client.flush()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "heldout", "both"), default="both")
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--trial", type=int, default=1)
    args = parser.parse_args()
    client = local_client(tracing=bool(args.replay))
    splits = ("dev", "heldout") if args.split == "both" else (args.split,)
    names = {}
    for split in splits:
        names[split], count = sync_split(client, split)
        print(f"{names[split]}: synced {count} frozen items", flush=True)
    if args.replay:
        rows = [json.loads(line) for line in args.replay.read_text().splitlines()]
        split = rows[0]["study_split"]
        result = replay_experiment(client, names[split], rows, args.trial)
        print(result.format())


if __name__ == "__main__":
    main()

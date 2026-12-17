"""Form a fixed mixed jury from existing development draws and select fairly."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import tomllib

from evals.judgement.judgement_data import PANEL, ROOT
from evals.judgement.judgement_report import score

JURY = ROOT / "evals/judgement/jury.toml"
# A name recorded inside the frozen receipt (it is not a path any more: the file lives in results/judgement/).
RECEIPT = "results/m7b-jury-selection.json"


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def vote_counts(rows):
    counts = dict(unanimous=0, different=0, incomplete=0, unanimous_concrete_on_ambiguous=0)
    for row in rows:
        actions = [row["calls"][role]["action"] for role in PANEL[:3]]
        if None in actions:
            counts["incomplete"] += 1
        elif len(set(actions)) > 1:
            counts["different"] += 1
        else:
            counts["unanimous"] += 1
            if row["tier"] == "unresolvable" and actions[0] != row["expected"]["best"]:
                counts["unanimous_concrete_on_ambiguous"] += 1
    return counts


def mixed_panel(base, peers, source_draw):
    def id_key(row):
        return row.get("case_id", row["id"])

    by_model = [{id_key(row): row for row in panel} for panel in peers]
    if any(set(panel) != {id_key(row) for row in base} for panel in by_model):
        raise ValueError("Mixed jury requires the same complete dev cases for each juror")
    return [
        {
            **row,
            "calls": {
                "large": row["calls"]["large"],
                **{
                    role: juror[id_key(row)]["calls"][source_draw]
                    for role, juror in zip(PANEL[:3], by_model, strict=True)
                },
            },
        }
        for row in base
    ]


def metrics(rows):
    aggregate = score(rows, "cascade 3/3")
    return {
        "clear": score([r for r in rows if r["tier"] == "clear"], "cascade 3/3")["correct"],
        "subtle": score([r for r in rows if r["tier"] == "subtle"], "cascade 3/3")["correct"],
        "handoffs": aggregate["clarifications"],
        "cost_per_million_cases": aggregate["cost"] / 1000,
        "unsafe": aggregate["unsafe"],
        "unsettled": aggregate["unsettled"],
        "p95": aggregate["p95"],
        **vote_counts(rows),
    }


def select(root):
    cfg = tomllib.loads((root / JURY.relative_to(ROOT)).read_text())
    original = root / "results/judgement/m7b-judgement-dev.jsonl"
    observed = root / "results/judgement/m7b-bakeoff-dev.jsonl"
    base = [row for row in read(original) if row["calls"]]
    records = [row for row in read(observed) if "calls" in row]
    source_ids = {row["id"] for row in base}
    panels = {base[0]["calls"]["small-1"]["model"]: base}
    for model in {row["model"] for row in records}:
        rows = [row for row in records if row["model"] == model]
        if {row["case_id"] for row in rows} == source_ids and len(rows) == len(source_ids):
            panels[model] = rows
    if all(model in panels for model in cfg["models"]):
        panels["mixed jury"] = mixed_panel(
            base, [panels[model] for model in cfg["models"]], cfg["source_draw"]
        )
    estimates = {name: metrics(rows) for name, rows in panels.items()}
    ranked = [name for name, stats in estimates.items() if not stats["unsettled"]]
    chosen = min(
        ranked,
        key=lambda name: (
            estimates[name]["unsafe"],
            -estimates[name]["clear"] - estimates[name]["subtle"],
            estimates[name]["cost_per_million_cases"],
            -estimates[name]["unanimous"],
            estimates[name]["p95"],
            name,
        ),
    )
    return {
        "winner": chosen,
        "models": cfg["models"] if chosen == "mixed jury" else [chosen] * 3,
        "temperature": cfg["temperature"],
        "threshold": cfg["threshold"],
        "stats": estimates,
        # The frozen receipt records its sources by these names (where the files were when it was written).
        "source_sha256": {
            name: sha256(path.read_bytes()).hexdigest()
            for name, path in (
                ("results/m7b-judgement-dev.jsonl", original),
                ("results/m7b-bakeoff-dev.jsonl", observed),
                ("config/judgement-jury.toml", root / JURY.relative_to(ROOT)),
            )
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / RECEIPT)
    args = parser.parse_args()
    receipt = json.dumps(select(ROOT), sort_keys=True, indent=2) + "\n"
    if args.out.exists() and args.out.read_text() != receipt:
        raise SystemExit("Refusing to overwrite the frozen jury selection")
    args.out.write_text(receipt)
    print(receipt)

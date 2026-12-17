"""Freeze the redesigned claim-abuse set (v2): abuse signals only in unstructured inputs.

``facts.py`` draws hidden facts and computes labels. ``render.py`` turns them into evidence. This script writes the
evidence and the labels to separate files, so an arm that loads only the evidence cannot see a label:

    data/commerce/claim-abuse-v2/{dev,heldout}.jsonl          evidence only
    data/commerce/claim-abuse-v2/{dev,heldout}-labels.jsonl   id, label, hidden facts (scoring only)
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from evals.abuse.facts import SEED, generate_facts
from evals.abuse.render import render

ROOT = Path(__file__).resolve().parents[2]
SPLITS = {"dev": 60, "heldout": 120}
DIRECTORY = ROOT / "data/commerce/claim-abuse-v2"


def dump(rows):
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows).encode()


def build():
    facts = generate_facts(SPLITS)
    evidence, labels = {}, {}
    for split, rows in facts.items():
        evidence[split] = [render(f, f"{SEED}:{f['id']}") for f in rows]
        labels[split] = [{"id": f["id"], "label": f["label"], "facts": f} for f in rows]
    return evidence, labels


def freeze(where=DIRECTORY):
    where.mkdir(parents=True, exist_ok=True)
    evidence, labels = build()
    manifest = {"seed": SEED, "splits": {}}
    for split in SPLITS:
        payload, answers = dump(evidence[split]), dump(labels[split])
        (where / f"{split}.jsonl").write_bytes(payload)
        (where / f"{split}-labels.jsonl").write_bytes(answers)
        manifest["splits"][split] = {
            "count": len(evidence[split]),
            "abuse": sum(r["label"] == "abuse" for r in labels[split]),
            "sha256": sha256(payload).hexdigest(),
            "labels_sha256": sha256(answers).hexdigest(),
        }
    (where / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def load(split, root=DIRECTORY):
    """Cases with evidence and label merged for scoring. Arms read ``structured`` and ``unstructured`` only."""
    manifest = json.loads((root / "manifest.json").read_text())["splits"][split]
    payload = (root / f"{split}.jsonl").read_bytes()
    answers = (root / f"{split}-labels.jsonl").read_bytes()
    if (
        sha256(payload).hexdigest() != manifest["sha256"]
        or sha256(answers).hexdigest() != manifest["labels_sha256"]
    ):
        raise ValueError("The frozen claim-abuse split changed")
    rows = [json.loads(line) for line in payload.splitlines()]
    by_id = {r["id"]: r["label"] for r in map(json.loads, answers.splitlines())}
    return [
        {**row, "label": by_id[row["id"]], "value_eur": row["structured"]["order"]["value_eur"]}
        for row in rows
    ], manifest["sha256"]


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    freeze()


if __name__ == "__main__":
    main()

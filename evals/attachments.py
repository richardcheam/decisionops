"""Resolve a scenario's declared carrier attachment to a frozen synthetic source."""

from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data/commerce/evidence-v1"
FAMILY_FIXTURES = {
    "clear_note": ("note", 0),
    "ambiguous_note": ("note", 2),
    "clean_slip": ("slip", 1),
    "degraded_slip": ("slip", 2),
    "damage_photo": ("damage", 0),
}


def fixture_sources():
    return {
        row["id"]: row
        for row in (json.loads(line) for line in (ROOT / "labels.jsonl").read_text().splitlines())
    }


def resolve(row, fixtures):
    kind, index = FAMILY_FIXTURES[row["evidence_family"]]
    record = fixtures[f"{row['split']}-{kind}-{index}"]
    if kind == "note":
        return {"source": record["id"], "carrier_note": record["text"]}
    path = ROOT / record["image"]
    digest = sha256(path.read_bytes()).hexdigest()
    if digest != record["sha256"]:
        raise ValueError(f"Synthetic attachment changed: {record['id']}")
    return {
        "source": record["id"],
        "path": str(path.relative_to(ROOT.parents[2])),
        "sha256": digest,
    }

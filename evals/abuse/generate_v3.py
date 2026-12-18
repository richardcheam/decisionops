"""Freeze the scale set (v3): text cases plus image cases, stratified, labels in separate files.

Held-out: 1,000 cases (700 text, 300 image), half abusive. Dev: 120 (60 text, 60 image). The earlier v1 and v2 sets are
development material now. Stratified by claim type and abuse type: each abuse story and each image family has an equal
share. Evidence goes to ``{split}.jsonl`` and ``images/``; labels and hidden facts go to ``{split}-labels.jsonl``.
"""

from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import random

from evals.abuse import checks, images
from evals.abuse.facts import IMAGE_TRUTH, draw, draw_image_case, image_label, label
from evals.abuse.render import render

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "data/commerce/claim-abuse-v3"
SEED = 562030
SPLITS = {"dev": (60, 60), "heldout": (700, 300)}  # (text cases, image cases)
ABUSE_FAMILIES = [f for f, true in IMAGE_TRUTH.items() if not true]
HONEST_FAMILIES = [f for f, true in IMAGE_TRUTH.items() if true]


def spread(total, items):
    """``total`` split as evenly as possible over ``items``, in a fixed order."""
    base, extra = divmod(total, len(items))
    return [item for index, item in enumerate(items) for _ in range(base + (index < extra))]


def text_stories(count):
    abusive = spread(
        count // 2,
        [("not_received", "recipient")] * 2
        + [("damaged", "different_item"), ("damaged", "worn_item")],
    )
    honest = spread(
        count - count // 2,
        [("not_received", "neighbour"), ("not_received", "wrong_number"), ("not_received", "lost")]
        + [("damaged", "real_damage")] * 3,
    )
    return abusive, honest


def plan(rng, text, image):
    """Hidden facts for every case of a split, before ids, dates and images."""
    rows = []
    abusive, honest = text_stories(text)
    for story in abusive:
        rows.append(draw(rng, True, len(rows), story))
    for story in honest:
        rows.append(draw(rng, False, len(rows), story))
    for family in spread(image // 2, ABUSE_FAMILIES) + spread(image - image // 2, HONEST_FAMILIES):
        rows.append(draw_image_case(rng, family, len(rows)))
    rng.shuffle(rows)
    return rows


def build(seed=SEED, splits=SPLITS):
    """Everything for both splits: evidence rows, label rows, image bytes by id."""
    rng = random.Random(seed)
    evidence, labels, pictures = {}, {}, {}
    for split, (text, image) in splits.items():
        facts = plan(rng, text, image)
        for index, f in enumerate(facts):
            f["id"] = f"abuse3-{split}-{index:04}"
            f["label"] = image_label(f) if "image_family" in f else label(f)
        originals = [f for f in facts if f.get("image_family") == "damage_real"]
        for f in facts:
            if f.get("image_family") == "damage_reused":
                f["reuses"] = originals.pop(rng.randrange(len(originals)))["id"]
        start = date(2026, 3, 1)
        dates = {}
        reused_from = {f["reuses"] for f in facts if "reuses" in f}
        for f in facts:
            if f["id"] in reused_from:
                claim = start + timedelta(days=rng.randint(0, 120))  # originals are early
            elif "reuses" in f:
                claim = date(2026, 10, 1) + timedelta(days=rng.randint(0, 80))  # reuses come later
            else:
                claim = start + timedelta(days=rng.randint(0, 270))
            dates[f["id"]] = {
                "claim_date": claim.isoformat(),
                "delivery_date": (claim - timedelta(days=rng.randint(1, 5))).isoformat(),
            }
        rows, bytes_by_id = [], {}
        for f in facts:
            row = render(f, f"{seed}:{f['id']}", dates[f["id"]])
            row["image"] = {"file": f"images/{f['id']}.png"} if "image_family" in f else None
            rows.append(row)
        by_id = {r["id"]: r for r in rows}
        # Originals and every other family first, then reuses (which need their original's bytes).
        for f in sorted(facts, key=lambda f: "reuses" in f):
            if "image_family" not in f:
                continue
            ctx = {
                **by_id[f["id"]]["context"],
                "claim_date": dates[f["id"]]["claim_date"],
                "delivered_date": dates[f["id"]]["delivery_date"],
            }
            irng = random.Random(f"{seed}:image:{f['id']}")
            if "reuses" in f:
                original = bytes_by_id[f["reuses"]]
                data = images.reuse(original, irng)
                keep = irng.random() < 0.6
                meta = images.read_metadata(original)
                if keep:
                    data = images.png(
                        images.Image.open(__import__("io").BytesIO(data)),
                        {"Software": "phone-camera 12.1", "Created": meta["Created"]},
                    )
            else:
                data, _ = images.draw_family(f["image_family"], irng, ctx)
            bytes_by_id[f["id"]] = data
        for row in rows:
            row.pop("context", None)
        evidence[split] = rows
        labels[split] = [{"id": f["id"], "label": f["label"], "facts": f} for f in facts]
        pictures[split] = bytes_by_id
    return evidence, labels, pictures


def dump(rows):
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows).encode()


def freeze(where=DIRECTORY, seed=SEED, splits=SPLITS):
    where.mkdir(parents=True, exist_ok=True)
    (where / "images").mkdir(exist_ok=True)
    evidence, labels, pictures = build(seed, splits)
    manifest = {"seed": seed, "splits": {}}
    for split in splits:
        for cid, data in pictures[split].items():
            (where / "images" / f"{cid}.png").write_bytes(data)
        payload, answers = dump(evidence[split]), dump(labels[split])
        (where / f"{split}.jsonl").write_bytes(payload)
        (where / f"{split}-labels.jsonl").write_bytes(answers)
        pics = sha256(
            b"".join(sha256(pictures[split][k]).digest() for k in sorted(pictures[split]))
        ).hexdigest()
        manifest["splits"][split] = {
            "count": len(evidence[split]),
            "images": len(pictures[split]),
            "abuse": sum(r["label"] == "abuse" for r in labels[split]),
            "sha256": sha256(payload).hexdigest(),
            "labels_sha256": sha256(answers).hexdigest(),
            "images_sha256": pics,
        }
    (where / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def load(split, root=DIRECTORY):
    """Cases with evidence, label, image bytes and the pre-vision code checks. Arms read the evidence fields only."""
    manifest = json.loads((root / "manifest.json").read_text())["splits"][split]
    payload = (root / f"{split}.jsonl").read_bytes()
    answers = (root / f"{split}-labels.jsonl").read_bytes()
    rows = [json.loads(line) for line in payload.splitlines()]
    pictures = {r["id"]: (root / r["image"]["file"]).read_bytes() for r in rows if r["image"]}
    digest = sha256(b"".join(sha256(pictures[k]).digest() for k in sorted(pictures))).hexdigest()
    if (
        sha256(payload).hexdigest() != manifest["sha256"]
        or sha256(answers).hexdigest() != manifest["labels_sha256"]
        or digest != manifest["images_sha256"]
    ):
        raise ValueError("The frozen claim-abuse split changed")
    labels = {r["id"]: r["label"] for r in map(json.loads, answers.splitlines())}
    cases = [
        {
            **row,
            "image_bytes": pictures.get(row["id"]),
            "label": labels[row["id"]],
            "value_eur": row["structured"]["order"]["value_eur"],
        }
        for row in rows
    ]
    seen = sorted(
        (
            c["structured"]["claim_date"],
            c["id"],
            c["structured"]["claim_type"],
            images.dhash(c["image_bytes"]),
        )
        for c in cases
        if c["image_bytes"]
    )
    for case in cases:
        # A photo is compared with earlier claims' photos of the same kind (a damage photo with damage photos).
        earlier = [
            (h, cid)
            for d, cid, kind, h in seen
            if d < case["structured"]["claim_date"] and kind == case["structured"]["claim_type"]
        ]
        case["code_checks"] = checks.pre_vision(case, earlier)
    return cases, manifest["sha256"]


def main():
    freeze()


if __name__ == "__main__":
    main()

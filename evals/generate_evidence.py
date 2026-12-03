"""Render reproducible fictional parcel evidence for M5c."""

import argparse
import hashlib
from html import escape
import json
from pathlib import Path
import subprocess


def examples():
    # Keep wording and visual variants separate across development and held-out.
    notes = {
        "dev": [
            ("Left in locker 12.", {"location_type": "locker"}),
            ("Signed by M. Renard.", {"signature_present": True, "delivered_to": "M. Renard"}),
            ("Address not found.", {"problem_stated": "Address not found"}),
        ],
        "heldout": [
            ("Parcel handed to the reception desk.", {"location_type": "reception"}),
            (
                "Signature on file for L. Martin.",
                {"signature_present": True, "delivered_to": "L. Martin"},
            ),
            ("Access code failed at the entrance.", {"problem_stated": "Access code failed"}),
        ],
    }
    for split, rows in notes.items():
        for index, (text, labels) in enumerate(rows):
            yield {
                "id": f"{split}-note-{index}",
                "split": split,
                "kind": "note",
                "text": text,
                "labels": labels,
            }
    for split, dates in (
        ("dev", ("2026-03-16", "2026-04-04", "2026-04-19")),
        ("heldout", ("2026-05-02", "2026-06-03", "2026-06-17")),
    ):
        for index, date in enumerate(dates):
            yield {
                "id": f"{split}-slip-{index}",
                "split": split,
                "kind": "slip",
                "labels": {
                    "delivered_date": date,
                    "signature_present": index != 1,
                    "address_match": index != 2,
                },
            }
            yield {
                "id": f"{split}-damage-{index}",
                "split": split,
                "kind": "damage",
                "labels": {"damage_visible": index != 1, "item_match": index != 2},
            }


def render(row):
    labels = row["labels"]
    heldout = row["split"] == "heldout"
    index = int(row["id"].rsplit("-", 1)[1])
    angle = (-8, 3, 8)[index] if heldout else (-3, 0, 3)[index]
    blur = (0.45, 0.1, 0.65)[index] if heldout else (0, 0.15, 0)[index]
    if row["kind"] == "slip":
        address = "17 rue des Bleuets" if labels["address_match"] else "71 rue des Bleuets"
        date = escape(labels["delivered_date"])
        signature = (
            '<path d="M92 218 q24 -61 33 -21 t38 4 t45 -6" fill="none" stroke="#1b364c" stroke-width="4"/>'
            if labels["signature_present"]
            else ""
        )
        subject = f"""<rect x="57" y="23" width="360" height="273" rx="4" fill="#fffcf0"/>
<text x="84" y="67" font-weight="bold">Fictional delivery record</text>
<text x="84" y="116">Delivered: {date}</text>
<text x="84" y="155">Address: {address}</text>
<text x="84" y="197">Recipient signature</text>
<path d="M84 226 H376" stroke="#899"/>
{signature}"""
    else:
        body = (
            '<path d="M123 129 Q141 45 183 80 Q205 95 212 129 M249 129 Q260 55 304 78 Q321 92 333 129" fill="none" stroke="#746247" stroke-width="14"/>'
            '<path d="M98 129 H369 L345 272 H125 Z" fill="#d0af78" stroke="#746247" stroke-width="4"/>'
            if labels["item_match"]
            else '<rect x="116" y="118" width="240" height="150" rx="24" fill="#895340"/><path d="M122 143 H352" stroke="#dbba93" stroke-width="7"/>'
        )
        damage = (
            '<path d="M243 155 l-20 25 25 8 -31 36 42 -26 -24 -15 20 -29z" fill="#36281e"/>'
            if labels["damage_visible"]
            else ""
        )
        subject = body + damage
    return f"""<!doctype html><meta charset="utf-8"><style>body{{margin:0}}</style>
<svg width="480" height="320" viewBox="0 0 480 320" xmlns="http://www.w3.org/2000/svg">
<defs><linearGradient id="light"><stop stop-color="#60584e"/><stop offset="1" stop-color="#b1a99a"/></linearGradient></defs>
<rect width="480" height="320" fill="url(#light)"/>
<g transform="rotate({angle} 240 160)" style="filter:blur({blur}px) drop-shadow(5px 8px 8px #38342a)" font-family="sans-serif" font-size="21" fill="#191919">{subject}</g>
</svg>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chromium", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rows = list(examples())
    for row in rows:
        if row["kind"] == "note":
            continue
        page = args.out / (row["id"] + ".html")
        image = page.with_suffix(".png")
        page.write_text(render(row), encoding="utf-8")
        subprocess.run(
            [
                str(args.chromium.resolve()),
                "--no-sandbox",
                "--disable-gpu",
                "--hide-scrollbars",
                "--window-size=480,320",
                f"--screenshot={image.resolve()}",
                page.resolve().as_uri(),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
        row["image"] = image.name
        row["sha256"] = hashlib.sha256(image.read_bytes()).hexdigest()
    (args.out / "labels.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )


if __name__ == "__main__":
    main()

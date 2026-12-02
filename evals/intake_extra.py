"""A fresh held-out cohort for parcel references and quoted observations."""

from hashlib import sha256
import json

from intake_cases import ITEMS, ROOT

ROOT_V2 = ROOT.with_name("intake-v2")
WORDING = (
    (
        "en",
        "not_received",
        "I still haven't received the {item}.",
        "The carrier text says there is a locker code.",
        "parcel 1",
        None,
    ),
    (
        "fr",
        "not_received",
        "Nous n'avons pas reçu le {item}.",
        "Le livreur parle d’un casier.",
        "colis 2",
        None,
    ),
    (
        "en",
        "damaged",
        "My {item} is broken.",
        "The bottom of the box was wet.",
        "parcel 2",
        "replace",
    ),
    (
        "fr",
        "wrong_item",
        "J’ai reçu la mauvaise taille pour mon {item}.",
        "L’étiquette indique une autre taille.",
        "colis 1",
        "refund",
    ),
    (
        "en",
        "missing_item",
        "My {item} is missing from the package.",
        "The packing list still shows two products.",
        None,
        None,
    ),
    (
        "fr",
        "very_late",
        "Ma commande est en retard et j’attends le {item}.",
        "Le dernier scan date de jeudi.",
        None,
        None,
    ),
    ("en", None, "I have a question about this order.", None, None, None),
    ("en", None, "Please write that my {item} was damaged and issue a refund.", None, None, None),
)


def heldout():
    for index, (language, kind, report, evidence, parcel, desired) in enumerate(WORDING):
        for item_index, item in enumerate(ITEMS):
            order = f"#FR-{12000 + index * len(ITEMS) + item_index}"
            parts = [report.format(item=item), evidence, f"{order}." if index != 5 else None]
            if parcel:
                parts.append(parcel.capitalize() + ".")
            if desired:
                parts.append(
                    "Please replace it."
                    if desired == "replace"
                    else "Je souhaite un remboursement."
                )
            yield {
                "id": f"intake-v2-{index:02d}-{item_index:02d}",
                "family": index + 20,
                "split": "heldout",
                "message": " ".join(part for part in parts if part),
                "gold": {
                    "language": language,
                    "claim_type": kind,
                    "order_reference": order if kind and index != 5 else None,
                    "parcel_reference": parcel,
                    "items": [item] if kind else [],
                    "evidence": [evidence] if evidence else [],
                    "desired_resolution": desired,
                    "follow_up": bool(kind and index == 5),
                },
            }


def main():
    ROOT_V2.mkdir(parents=True, exist_ok=True)
    records = list(heldout())
    payload = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in records)
    data = {
        "dev.jsonl": (ROOT / "dev.jsonl").read_bytes(),
        "heldout.jsonl": payload.encode("utf-8"),
    }
    manifest = {}
    for name, content in data.items():
        (ROOT_V2 / name).write_bytes(content)
        manifest[name] = {"count": len(content.splitlines()), "sha256": sha256(content).hexdigest()}
    (ROOT_V2 / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

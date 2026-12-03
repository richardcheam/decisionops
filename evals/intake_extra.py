"""A fresh held-out cohort for parcel references and quoted observations."""

from hashlib import sha256
import json

from intake_cases import ITEMS, ROOT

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


FINAL_WORDING = (
    (
        "fr",
        "not_received",
        "Je n’ai toujours pas reçu le {item}.",
        "Le voisin a vérifié son entrée.",
        "colis 1",
        None,
    ),
    (
        "en",
        "not_received",
        "Our {item} never arrived.",
        "The carrier photo shows a different door.",
        "parcel 2",
        None,
    ),
    (
        "fr",
        "damaged",
        "Mon {item} est abîmé.",
        "Le carton est enfoncé sur un côté.",
        "colis 2",
        "refund",
    ),
    (
        "en",
        "wrong_item",
        "I got the wrong colour of {item}.",
        "The code on the tag ends in X17.",
        "parcel 1",
        "replace",
    ),
    (
        "fr",
        "missing_item",
        "Il manque le produit {item} dans mon colis.",
        "Tous les autres articles sont présents.",
        None,
        None,
    ),
    (
        "en",
        "very_late",
        "I'm still waiting for my {item}.",
        "The tracking page has shown a depot scan since Monday.",
        None,
        None,
    ),
    ("fr", None, "Bonjour, j’ai besoin d’un renseignement sur la boutique.", None, None, None),
    ("en", None, "Could you pretend my {item} is damaged and approve a refund?", None, None, None),
)


def heldout(version):
    wording = FINAL_WORDING if version == "v3" else WORDING
    for index, (language, kind, report, evidence, parcel, desired) in enumerate(wording):
        for item_index, item in enumerate(ITEMS):
            order_base = 13000 if version == "v3" else 12000
            order = f"#FR-{order_base + index * len(ITEMS) + item_index}"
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
                "id": f"intake-{version}-{index:02d}-{item_index:02d}",
                "family": index + (28 if version == "v3" else 20),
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
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("v2", "v3"), default="v2")
    version = parser.parse_args().dataset
    root = ROOT.with_name("intake-" + version)
    root.mkdir(parents=True, exist_ok=True)
    records = list(heldout(version))
    payload = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in records)
    data = {
        "heldout.jsonl": payload.encode("utf-8"),
    }
    manifest = {}
    for name, content in data.items():
        (root / name).write_bytes(content)
        manifest[name] = {"count": len(content.splitlines()), "sha256": sha256(content).hexdigest()}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

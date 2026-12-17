"""Run and score frozen fictional intake cases through the local product adapter."""

import argparse
from collections import Counter
import json
import re
from hashlib import sha256
from pathlib import Path
import sys
import time

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.intake.intake_cases import ROOT

FIELDS = (
    "claim_type",
    "language",
    "order_reference",
    "parcel_reference",
    "items",
    "evidence",
    "desired_resolution",
)


def prediction(claim):
    if claim is None:
        return {}
    return {
        "claim_type": claim.claim_type.value,
        "language": claim.language.value,
        "order_reference": claim.order_reference.value if claim.order_reference else None,
        "parcel_reference": claim.parcel_reference.value if claim.parcel_reference else None,
        "items": [item.value for item in claim.items],
        "evidence": [finding.quote for finding in claim.evidence],
        "desired_resolution": claim.desired_resolution.value if claim.desired_resolution else None,
    }


def values(value, field):
    sequence = value if isinstance(value, list) else [value]
    normalized = {str(part).strip().casefold() for part in sequence if part is not None}
    if field == "parcel_reference":
        return {re.sub(r"^(?:parcel|colis)\s+#?", "", part).rstrip(".") for part in normalized}
    if field == "evidence":
        return {part.rstrip(".") for part in normalized}
    return {part.lstrip("#") for part in normalized} if field == "order_reference" else normalized


def score(records):
    counts = {field: Counter() for field in FIELDS}
    for record in records:
        for field in FIELDS:
            truth = values(record["gold"].get(field), field)
            observed = values(record["prediction"].get(field), field)
            counts[field].update(
                tp=len(truth & observed), fp=len(observed - truth), fn=len(truth - observed)
            )
    metrics = {}
    for field, counts_for_field in counts.items():
        tp, fp, fn = (counts_for_field[key] for key in ("tp", "fp", "fn"))
        metrics[field] = {
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
            **counts_for_field,
        }
    return {
        "rows": len(records),
        "outcomes": dict(Counter(record["outcome"] for record in records)),
        "follow_up_count": sum(record["follow_up"] for record in records),
        "expected_follow_up_count": sum(record["gold"]["follow_up"] for record in records),
        "follow_up_rate": sum(record["follow_up"] for record in records) / len(records),
        "fields": metrics,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("v1", "v2", "v3"), default="v1")
    parser.add_argument("--split", choices=("dev", "heldout"), required=True)
    parser.add_argument("--model", default="qwen35-local:2b")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--resume", action="store_true", help="skip case ids already recorded in --out"
    )
    args = parser.parse_args()
    if args.limit is not None and (args.split != "dev" or args.limit < 1):
        parser.error("--limit is available only for a positive-sized development slice")

    from decisionops.chat.intake import extract_delivery_claim, next_intake_step, parse_claim
    from decisionops.llm.model import ChatModel

    name = f"{args.split}.jsonl"
    root = ROOT.with_name("intake-" + args.dataset) if args.split == "heldout" else ROOT
    data = (root / name).read_bytes()
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))[name]
    lines = data.splitlines()
    if sha256(data).hexdigest() != manifest["sha256"] or len(lines) != manifest["count"]:
        raise ValueError("Frozen intake data does not match the manifest")
    model = ChatModel(args.model, "http://127.0.0.1:11434")
    records = []
    args.out.parent.mkdir(parents=True, exist_ok=True)
    completed = set()
    if args.resume and args.out.exists():
        with args.out.open(encoding="utf-8") as previous:
            for entry in previous:
                record = json.loads(entry)
                if record.get("dataset") != args.dataset or record.get("model") != args.model:
                    raise ValueError("Existing JSONL belongs to a different dataset or model")
                if record["id"] in completed:
                    raise ValueError(f"Duplicate completed case id: {record['id']}")
                completed.add(record["id"])
                records.append(record)
    elif args.out.exists():
        raise FileExistsError(args.out)
    with args.out.open("a" if args.resume else "x", encoding="utf-8") as stream:
        for line in lines[: args.limit]:
            row = json.loads(line)
            if row["id"] in completed:
                continue
            start = time.monotonic()
            outcome = "ok"
            claim = None
            try:
                raw = extract_delivery_claim(model, row["message"])
                claim = parse_claim(raw, row["message"])
                if claim is None:
                    outcome = "no_grounded_claim"
            except (TimeoutError, ValueError) as error:
                outcome = "timeout" if isinstance(error, TimeoutError) else "invalid_or_unavailable"
            observed = prediction(claim)
            # Every stated gold order number is owned in the fixture. The app binds
            # from the customer's text and store, independently of model extraction.
            bound = bool(row["gold"]["order_reference"])
            record = {
                "id": row["id"],
                "dataset": args.dataset,
                "model": model.model,
                "gold": row["gold"],
                "prediction": observed,
                "outcome": outcome,
                "elapsed_ms": round((time.monotonic() - start) * 1000),
                "follow_up": next_intake_step(claim, bound=bound, asked=False, submitted=False)
                == "clarify",
            }
            records.append(record)
            completed.add(row["id"])
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()
    print(json.dumps({"split": args.split, "model": args.model, **score(records)}, indent=2))


if __name__ == "__main__":
    main()

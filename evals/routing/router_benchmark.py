"""Run frozen intent samples through the existing Ollama route contract."""

import argparse
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from decisionops.chat.actions import CUSTOMER_KINDS, STAFF_KINDS
from decisionops.chat.calibration import VARIANTS, reference, signal
from decisionops.llm.model import ChatModel
from evals.routing.router_data import FOLDER, abcd


def inputs(split, archive):
    payload = (FOLDER / f"{split}.jsonl").read_bytes()
    target = json.loads((FOLDER / "manifest.json").read_text())["splits"][split]
    rows = [json.loads(line) for line in payload.splitlines()]
    if sha256(payload).hexdigest() != target["sha256"] or len(rows) != target["count"]:
        raise ValueError("Frozen fictional routing data changed")
    references = abcd(archive, split)
    if (
        sha256(json.dumps(references, sort_keys=True).encode()).hexdigest()
        != target["abcd_reference_sha256"]
    ):
        raise ValueError("Frozen ABCD input selections changed")
    return rows + references


def sample(model, row, variant):
    role = row["role"]
    actions = CUSTOMER_KINDS if role == "customer" else STAFF_KINDS
    rules = reference(role, row["message"])
    start = time.monotonic()
    error = None
    raw = None
    try:
        raw = model.route(
            {"role": role, "message": row["message"], "allowed_actions": list(actions)},
            guidance=VARIANTS[variant],
        )["kind"]
    except Exception as failure:
        error = type(failure).__name__
    return {
        "id": row["id"],
        "role": role,
        "corpus": row["corpus"],
        "expected": row["expected"],
        "split": row["split"],
        "variant": variant,
        "predicted": raw,
        "signal": signal(raw, rules),
        "elapsed_ms": round((time.monotonic() - start) * 1000),
        "error": error,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--abcd", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if (args.split == "test") != bool(args.selection):
        parser.error("Use a frozen development calibration for testing only")
    model = ChatModel.from_environment(provider="ollama")
    chosen = json.loads(args.selection.read_text()) if args.selection else None
    if chosen and chosen["model"] != model.model:
        parser.error("Evaluation model differs from the frozen calibration")
    rows = inputs(args.split, args.abcd)
    protocol = sha256(
        json.dumps(
            {
                "model": model.model,
                "variants": VARIANTS,
                "chosen": chosen,
                "rows": [r["id"] for r in rows],
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    print(f"{len(rows)} inputs planned. Model {model.model}. Local only. Tracing off.", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("a+" if args.resume else "x+", encoding="utf-8") as output:
        fcntl.flock(output, fcntl.LOCK_EX | fcntl.LOCK_NB)
        output.seek(0)
        existing = [json.loads(line) for line in output]
        keys = {(value["id"], value["variant"]) for value in existing}
        if len(keys) != len(existing) or any(row["protocol"] != protocol for row in existing):
            raise ValueError("Cannot resume a different routing protocol")
        for row in rows:
            variants = ("original", chosen["roles"][row["role"]]["variant"]) if chosen else VARIANTS
            for variant in dict.fromkeys(variants):
                if (row["id"], variant) in keys:
                    continue
                value = sample(model, row, variant)
                output.write(
                    json.dumps({**value, "model": model.model, "protocol": protocol}) + "\n"
                )
                output.flush()
                os.fsync(output.fileno())
                print(row["id"], variant, value["predicted"], value["error"] or "", flush=True)


if __name__ == "__main__":
    main()

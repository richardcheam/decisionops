"""Preserve original M7b observations and retry only explicitly throttled draws."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from random import uniform
from time import monotonic, sleep

from decisionops.llm.spend import RunSpend, model_catalog
from evals.database import isolated_schema
from evals.judgement.judgement import (
    CAP,
    COSTS,
    journal,
    measure_call,
    model_input,
    prepare,
    state_path,
)
from evals.judgement.judgement_data import ROOT, load

ORIGINAL = ROOT / "results/judgement/m7b-judgement-heldout.jsonl"
RECOVERY = ROOT / "results/judgement/m7b-judgement-recovery.jsonl"
THROTTLED = "ThrottlingException"
MAX_ATTEMPTS = 5
MIN_INTERVAL = 3.25


def recover(database, output):
    original_bytes = ORIGINAL.read_bytes()
    source = [json.loads(line) for line in original_bytes.splitlines()]
    cases, digest = load("heldout")
    by_id = {row["id"]: row for row in cases}
    signature = sha256(original_bytes + digest.encode() + Path(__file__).read_bytes()).hexdigest()
    pending = [
        (row, role, call)
        for row in source
        for role, call in row["calls"].items()
        if role.startswith("small") and call["error"] == THROTTLED
    ]
    catalogue = model_catalog(COSTS)
    ledger = RunSpend(state_path() / "budget.sqlite", CAP)
    next_request = 0.0
    with (
        journal(output, signature) as (done, append),
        journal(output.with_suffix(".attempts.jsonl"), signature) as (attempts, save_attempt),
        isolated_schema(database) as engine,
    ):
        for row, role, original in pending:
            ident = original["id"]
            if ident in done:
                continue
            case = by_id[row["id"]]
            options, _ = prepare(engine, case)
            features, indexed = model_input(case, options)
            recorded = []
            for n in range(MAX_ATTEMPTS):
                attempt_id = f"{ident}:{n}"
                if attempt_id not in attempts:
                    sleep(max(0.0, next_request - monotonic()))
                    dispatched = monotonic()
                    call = measure_call(
                        case,
                        original["model"],
                        f"{signature}:{attempt_id}",
                        role,
                        catalogue,
                        ledger,
                        features,
                        indexed,
                    )
                    next_request = dispatched + MIN_INTERVAL
                    if call["error"] == THROTTLED:
                        # AWS explicitly rejected this inference. Unknown transport outcomes
                        # keep their reservations and are never retried automatically.
                        ledger.settle(f"{signature}:{attempt_id}", {"rejected": 0})
                        call["unsettled_nanos"] = 0
                    save_attempt({"id": attempt_id, "call": call})
                    if call["error"] == THROTTLED:
                        delay = min(60, 2 ** (n + 2))
                        next_request = max(next_request, monotonic() + uniform(delay / 2, delay))
                call = attempts[attempt_id]["call"]
                recorded.append(call)
                if call["error"] != THROTTLED:
                    break
            # The arm's service time includes failed provider attempts; queueing and
            # retry backoff are reported separately from this paired service estimate.
            replacement = {
                **recorded[-1],
                "elapsed_ms": sum(call["elapsed_ms"] for call in recorded),
            }
            append({"id": ident, "attempt_count": len(recorded), "call": replacement})
            print(ident, replacement["error"] or "ok", len(recorded), flush=True)


def apply_recovery(source, recovered):
    pending = {
        call["id"]
        for row in source
        for role, call in row["calls"].items()
        if role.startswith("small") and call["error"] == THROTTLED
    }
    by_id = {row["id"]: row["call"] for row in recovered}
    if set(by_id) != pending or len(by_id) != len(recovered):
        raise ValueError("Recovery must supply one observation per original throttled small draw")
    return [
        {**row, "calls": {role: by_id.get(call["id"], call) for role, call in row["calls"].items()}}
        for row in source
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.out.exists() and not args.resume:
        parser.error("Use --resume to continue a recovery journal")
    recover(os.environ["COMMERCE_TEST_DATABASE_URL"], args.out)

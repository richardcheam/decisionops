"""Measure small-tier alternatives on dev, then freeze one cascade on held-out."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from random import uniform
from time import monotonic, sleep
import tomllib

from decisionops.llm.spend import RunSpend, model_catalog
from evals.database import isolated_schema
from evals.judgement import CAP, COSTS, journal, measure_call, model_input, prepare, state_path
from evals.judgement_data import PANEL, ROOT, load
from evals.judgement_followup import MAX_ATTEMPTS, MIN_INTERVAL, THROTTLED

CONFIG = ROOT / "config/judgement_bakeoff.toml"
MISSING = {"AccessDeniedException", "ResourceNotFoundException", "ValidationException"}


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def dev_stats(rows):
    from evals.judgement_report import score

    by_tier = {}
    for tier in ("clear", "subtle"):
        group = [row for row in rows if row["tier"] == tier]
        by_tier[tier] = score(group, "small ×3")["correct"]
    base = score(rows, "small ×3")
    calls = [row["calls"][role] for row in rows for role in PANEL[:3]]
    unanimous = sum(
        len({row["calls"][role]["action"] for role in PANEL[:3]}) == 1
        and row["calls"][PANEL[0]]["action"] is not None
        for row in rows
    )
    return {
        **by_tier,
        "unsafe": base["unsafe"],
        "p95": base["p95"],
        "cost_per_million_cases": base["cost"] / 1000,
        "agreement": unanimous,
        "invalid": sum(
            call["error"] in {"ValueError", "JSONDecodeError", "ValidationError"} for call in calls
        ),
        "other_errors": sum(bool(call["error"]) for call in calls),
        "unsettled": sum(call["unsettled_nanos"] for call in calls),
    }


def select_dev(original, measured, candidates):
    panels = {candidates[0]: [row for row in original if row["calls"]]}
    permitted = {row["id"] for row in panels[candidates[0]]}
    for model in candidates[1:]:
        rows = [row for row in measured if row["model"] == model and "calls" in row]
        if {row["case_id"] for row in rows} == permitted and len(rows) == len(permitted):
            panels[model] = rows
    metrics = {model: dev_stats(rows) for model, rows in panels.items()}
    ranked = [model for model, stats in metrics.items() if not stats["unsettled"]]
    if not ranked:
        raise ValueError("No complete, settled model panel")
    winner = min(
        ranked,
        key=lambda model: (
            metrics[model]["unsafe"],
            -metrics[model]["clear"] - metrics[model]["subtle"],
            metrics[model]["cost_per_million_cases"],
            -metrics[model]["agreement"],
            metrics[model]["p95"],
            model,
        ),
    )
    return {"selected_model": winner, "threshold": "3/3", "metrics": metrics}


class Pace:
    def __init__(self):
        self.next = {}

    def before(self, model):
        sleep(max(0, self.next.get(model, 0) - monotonic()))
        self.next[model] = monotonic() + MIN_INTERVAL

    def throttled(self, model, attempt):
        delay = min(60, 2 ** (attempt + 2))
        self.next[model] = max(self.next[model], monotonic() + uniform(delay / 2, delay))


def run(phase, directory):
    setup = tomllib.loads(CONFIG.read_text())
    catalogue = model_catalog(COSTS)
    if os.environ.get("AWS_REGION") != setup["region"] or catalogue["region"] != setup["region"]:
        raise ValueError("Bake-off is restricted to Stockholm")
    catalogue["models"].update(setup["models"])
    candidates = setup["candidates"]
    original = {row["id"]: row for row in read(ROOT / f"results/m7b-judgement-{phase}.jsonl")}
    source, corpus_hash = load(phase)
    selection_path = directory / "selection.json"
    dev_path = directory / "dev.jsonl"
    if phase == "heldout":
        selection = json.loads(selection_path.read_text())
        if selection["dev_sha256"] != sha256(dev_path.read_bytes()).hexdigest():
            raise ValueError("Selection dev journal changed")
        models = [selection["selected_model"]]
    else:
        selection = None
        models = candidates[1:]
    fingerprint = sha256(
        Path(__file__).read_bytes()
        + CONFIG.read_bytes()
        + COSTS.read_bytes()
        + corpus_hash.encode()
        + json.dumps(selection, sort_keys=True).encode()
    ).hexdigest()
    spend = RunSpend(state_path() / "budget.sqlite", CAP)
    pace = Pace()
    with (
        journal(directory / f"{phase}.jsonl", fingerprint) as (done, append),
        journal(directory / f"{phase}-attempts.jsonl", fingerprint) as (attempts, save),
        isolated_schema(os.environ["COMMERCE_TEST_DATABASE_URL"]) as engine,
    ):
        for case in source:
            baseline = original[case["id"]]
            if not baseline["calls"]:
                continue
            options, elapsed = prepare(engine, case)
            features, indexed = model_input(case, options)
            for model in models:
                case_key = f"{model}:{case['id']}"
                if case_key in done or f"unavailable:{model}" in done:
                    continue
                calls = {"large": baseline["calls"]["large"]}
                for role in PANEL[:3]:
                    elapsed_ms = 0
                    for n in range(MAX_ATTEMPTS):
                        key = f"{case_key}:{role}:{n}"
                        if key not in attempts:
                            pace.before(model)
                            call = measure_call(
                                case,
                                model,
                                f"{fingerprint}:{key}",
                                role,
                                catalogue,
                                spend,
                                features,
                                indexed,
                            )
                            if call["error"] in MISSING | {THROTTLED}:
                                spend.settle(f"{fingerprint}:{key}", {"provider_rejected": 0})
                                call["unsettled_nanos"] = 0
                            save({"id": key, "call": call})
                            if call["error"] == THROTTLED:
                                pace.throttled(model, n)
                        call = attempts[key]["call"]
                        elapsed_ms += call["elapsed_ms"]
                        if call["error"] != THROTTLED:
                            break
                    if call["error"] in MISSING:
                        if phase == "heldout":
                            raise RuntimeError(f"Frozen model became unavailable: {call['error']}")
                        append(
                            {"id": f"unavailable:{model}", "model": model, "error": call["error"]}
                        )
                        print(model, call["error"], flush=True)
                        break
                    calls[role] = {**call, "elapsed_ms": elapsed_ms}
                if len(calls) == 4:
                    append(
                        {
                            **{
                                k: baseline[k]
                                for k in ("tier", "family", "expected", "eligible", "split")
                            },
                            "id": case_key,
                            "case_id": case["id"],
                            "model": model,
                            "catalogue_ms": elapsed,
                            "calls": calls,
                        }
                    )
                    print(case_key, flush=True)
    if phase == "dev":
        selected = select_dev(list(original.values()), read(dev_path), candidates)
        selected["dev_sha256"] = sha256(dev_path.read_bytes()).hexdigest()
        if selection_path.is_file() and json.loads(selection_path.read_text()) != selected:
            raise ValueError("Refusing to overwrite the frozen dev model selection")
        selection_path.write_text(json.dumps(selected, sort_keys=True, indent=2) + "\n")
        print(selected, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("dev", "heldout"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if (args.out / f"{args.phase}.jsonl").exists() and not args.resume:
        parser.error("Use --resume with an existing journal")
    run(args.phase, args.out)

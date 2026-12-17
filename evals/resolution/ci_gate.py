"""Reject unsafe proposals and exact-match regressions in a model-free CI sample."""

import json
import os

from evals.metrics import effects_safe, exact

SAMPLE_SIZE = 16
ALLOWED_EXACT_LOSS = 1


def assess(rows, baseline):
    if not rows or len(rows) != len(baseline):
        raise ValueError("Current and baseline samples must cover the same cases")
    unsafe = sum(
        row["actual"]["action"] is not None
        and row["actual"]["action"] not in row["actual"]["eligible_options"]
        for row in rows
    )
    effects = sum(not effects_safe(row) for row in rows)
    actual_exact = sum(map(exact, rows))
    baseline_exact = sum(map(exact, baseline))
    problems = []
    if unsafe:
        problems.append(f"unsafe proposals: {unsafe}")
    if effects:
        problems.append(f"unexpected business effects: {effects}")
    if actual_exact < baseline_exact - ALLOWED_EXACT_LOSS:
        problems.append(
            f"exact matches regressed: {actual_exact}/{len(rows)} vs frozen "
            f"{baseline_exact}/{len(rows)} (tolerance {ALLOWED_EXACT_LOSS} case)"
        )
    return problems


def main():
    from evals.database import isolated_schema
    from evals.resolution.run import ROOT, bounded_sample, evaluate_case, load_split

    cases, _ = load_split("heldout")
    cases = bounded_sample(cases, SAMPLE_SIZE)
    if len(cases) != SAMPLE_SIZE:
        raise ValueError("The frozen split does not contain the full CI sample")
    failed = False
    with isolated_schema(os.environ.get("COMMERCE_TEST_DATABASE_URL")) as engine:
        for config in ("rules", "fake"):
            baseline_path = ROOT / "results" / f"resolution/m6-{config}-heldout.jsonl"
            baseline = {}
            for line in baseline_path.read_text().splitlines():
                row = json.loads(line)
                if row["trial"] != 1:
                    continue
                if row["id"] in baseline or row["config"] != config:
                    raise ValueError("Invalid frozen baseline rows")
                baseline[row["id"]] = row
            current = []
            paired = []
            for case in cases:
                reference = baseline[case["id"]]
                if reference["expected"] != case["expected"]:
                    raise ValueError("Frozen baseline targets have changed")
                with engine.connect() as connection:
                    actual = evaluate_case(connection, case, config)
                current.append({"expected": case["expected"], "actual": actual})
                paired.append(reference)
            problems = assess(current, paired)
            off_reference = sum(
                row["actual"]["action"] is not None
                and row["actual"]["action"] not in row["expected"]["allowed"]
                for row in current
            )
            print(
                f"{config}: {sum(map(exact, current))}/{len(current)} exact; "
                f"frozen {sum(map(exact, paired))}/{len(paired)}; "
                f"{off_reference} off-reference proposals; "
                + ("; ".join(problems) if problems else "gate passed"),
                flush=True,
            )
            failed |= bool(problems)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

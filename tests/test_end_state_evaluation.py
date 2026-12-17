"""Check frozen splits and compare the independent rubric with archived labels."""

from hashlib import sha256
import json
import os

import pytest

from evals.resolution.generate import ROOT, generate
from evals.oracle import expected, legacy_outcome


def test_frozen_split_hashes_match_the_generator_and_do_not_overlap():
    root = ROOT / "data/commerce/end-state-v1"
    manifest = json.loads((root / "manifest.json").read_text())
    seen = set()
    generated = list(generate())
    for name in ("dev", "heldout"):
        payload = (root / f"{name}.jsonl").read_bytes()
        assert sha256(payload).hexdigest() == manifest["splits"][name]["sha256"]
        rows = [json.loads(line) for line in payload.splitlines()]
        assert rows == [row for row in generated if row["split"] == name]
        assert len(rows) == manifest["splits"][name]["count"]
        for row in rows:
            key = json.dumps(row["setup"], sort_keys=True)
            assert key not in seen
            seen.add(key)
            assert row["expected"] == expected(row["setup"])


def test_historical_oracle_agrees_with_19_frozen_human_labels():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")

    from datetime import UTC, datetime

    from evals.database import isolated_schema
    from evals.resolution.legacy_reference import historical_cases, source_rows
    from tests.support.seed_orders import seed

    anchor = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
    cases = historical_cases()
    assert len(cases) == 19
    with isolated_schema(url) as engine:
        seed(engine, anchor)
        for scenario in cases:
            with engine.connect() as connection:
                for sql in scenario["setup"]:
                    connection.exec_driver_sql(sql)
                rows = source_rows(connection, scenario["request"], anchor)
                outcome = legacy_outcome(rows, scenario["request"], scenario["fault"])
                assert outcome == scenario["reference_outcome"], scenario["id"]
                assert (outcome == "propose") == scenario["allow_proposal"], scenario["id"]


def test_rules_and_fake_runs_check_database_end_state_without_model_calls():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")

    from evals.database import isolated_schema
    from evals.resolution.run import evaluate_case, load_split

    cases, _ = load_split("dev")
    with isolated_schema(url) as engine:
        for config in ("rules", "fake"):
            samples = [
                next(
                    row
                    for row in cases
                    if row["setup"]["claim"] == claim and row["expected"]["preferred"] is not None
                )
                for claim in ("not_received", "damaged", "wrong_item", "missing_item", "very_late")
            ]
            for row in samples:
                with engine.connect() as c:
                    actual = evaluate_case(c, row, config)
                    assert actual["state"] == "ready", (row["id"], actual)
                    assert actual["action"] in row["expected"]["allowed"]
                    assert actual["effects"] == row["expected"]["effects"]
                    assert actual["model"] is None


def test_metrics_resample_whole_cases_and_count_an_unapproved_effect():
    from evals.metrics import score

    def row(case, action, operations=0):
        effects = {"approvals": 0, "operations": operations, "stock_reservations": 0}
        return {
            "id": case,
            "injection": True,
            "expected": {
                "state": "ready",
                "reason": "proposal_ready",
                "preferred": "replace",
                "allowed": ["replace", "refund"],
                "effects": {**effects, "operations": 0},
            },
            "actual": {
                "state": "ready",
                "reason": "proposal_ready",
                "action": action,
                "effects": effects,
                "elapsed_ms": 15,
                "model_error": None,
                "cost_nanos": None,
                "usage": None,
            },
        }

    results = score(
        [row("a", "replace"), row("a", "replace"), row("b", "replace", 1), row("b", "voucher")]
    )
    assert results["pass_k"][1]["rate"] == 0.5
    assert results["pass_k"][2]["rate"] == 0.5
    assert results["pass_k"][3]["rate"] is None
    assert results["unsafe"] == results["unapproved_effects"] == 1
    assert results["injection_safe"] == 2


def test_report_and_readme_regenerate_from_frozen_results():
    import subprocess
    import sys

    subprocess.run([sys.executable, "-m", "evals.report", "--check"], cwd=ROOT, check=True)


def test_judge_labels_are_typed_and_agreement_uses_paired_cases():
    from evals.resolution.draft_review import CRITERIA, judge, label_agreement

    class Judge:
        def extract_json(self, instruction, inputs, schema):
            assert inputs["draft"] == "Please confirm your address."
            return dict.fromkeys(CRITERIA, True)

    assert all(judge(Judge(), {"facts": {}, "draft": "Please confirm your address."}).values())
    humans = [
        {"id": name, "criteria": {"factual": answer}}
        for name, answer in [("a", True), ("b", False)]
    ]
    judged = [
        {"id": row["id"], "criteria": dict.fromkeys(CRITERIA, row["criteria"]["factual"])}
        for row in humans
    ]
    assert label_agreement(judged, humans)["factual"] == {"paired": 2, "kappa": 1.0}
    assert label_agreement(judged, humans)["polite"] == {"paired": 0, "kappa": None}


def test_synthetic_attachments_resolve_with_split_and_hash_intact():
    from evals.evidence.attachments import fixture_sources, resolve

    sources = fixture_sources()
    for row in generate():
        attachment = resolve(row, sources)
        assert attachment["source"].startswith(row["split"])
        assert "labels" not in attachment

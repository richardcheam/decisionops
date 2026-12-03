"""Check frozen splits and compare the independent rubric with archived labels."""

from hashlib import sha256
import json
import os

import pytest

from evals.generate import ROOT, generate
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
    from evals.legacy_reference import historical_cases, source_rows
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

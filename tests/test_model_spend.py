from pathlib import Path

import pytest

from decisionops.llm.spend import RunSpend, SpendLimit, charge_nanos, model_catalog


def test_catalog_charges_and_resumable_spend_reservations(tmp_path):
    catalog = model_catalog(Path(__file__).resolve().parents[1] / "config/model_costs.toml")
    model = catalog["selection"]["vision_candidates"][0]
    assert charge_nanos(catalog, model, 1000, 1000) == {"input": 2_000_000, "output": 6_000_000}
    path = tmp_path / "budget.sqlite"
    spend = RunSpend(path, "0.01")
    spend.reserve("first", {"input": 8_000_000})
    resumed = RunSpend(path, "0.01")
    with pytest.raises(SpendLimit, match="already"):
        resumed.reserve("first", {"input": 8_000_000})
    with pytest.raises(SpendLimit, match="cap"):
        resumed.reserve("second", {"input": 3_000_000})
    resumed.settle("first", {"input": 7_000_000})
    resumed.reserve("second", {"input": 3_000_000})
    with pytest.raises(ValueError, match="different budget"):
        RunSpend(path, "0.02")

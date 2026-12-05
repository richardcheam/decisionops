"""Exercise the shared reservations against migrated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier

import pytest

from decisionops.llm.public_budget import PublicModelBudget
from decisionops.llm.spend import SpendLimit
import test_commerce_execution


class TestPublicModelBudget:
    @pytest.fixture(autouse=True)
    def isolated_schema(self, request):
        if not os.environ.get("COMMERCE_TEST_DATABASE_URL"):
            pytest.skip("PostgreSQL integration is opt-in")
        fixture = test_commerce_execution.ExecutionRaceTests()
        request.addfinalizer(fixture.doCleanups)
        fixture.setUp()
        self.engine = fixture.engine
        self.schema = fixture.schema

    def test_concurrent_visitors_share_both_limits(self):
        barrier = Barrier(8)

        def reserve():
            budget = PublicModelBudget(self.engine, "0.50", "0.40", control_schema=self.schema)
            barrier.wait(timeout=10)
            try:
                return budget.reserve(100_000_000)
            except SpendLimit:
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            admitted = [call for call in pool.map(lambda _: reserve(), range(8)) if call]
        assert len(admitted) == 4
        budget = PublicModelBudget(self.engine, "0.50", "0.40", control_schema=self.schema)
        assert not budget.snapshot()["available"]
        budget.settle(admitted[0], 20_000_000)
        assert budget.snapshot()["daily_used_nanos"] == 320_000_000
        with pytest.raises(SpendLimit):
            budget.reserve(81_000_000)

    def test_budget_drift_closes_admission(self):
        budget = PublicModelBudget(self.engine, control_schema=self.schema)
        call = budget.reserve(10)
        with pytest.raises(SpendLimit):
            budget.settle(call, 11)
        assert not budget.snapshot()["available"]
        with pytest.raises(SpendLimit):
            budget.reserve(1)

    def test_outage_and_recovery_persist_across_processes(self):
        budget = PublicModelBudget(self.engine, control_schema=self.schema)
        lost = budget.reserve(200)
        budget.unavailable(lost)
        reader = PublicModelBudget(self.engine, control_schema=self.schema)
        assert reader.snapshot()["provider"] == "unavailable"
        assert reader.snapshot()["daily_used_nanos"] == 200
        other = budget.reserve(40)
        budget.settle(other, 20)
        assert reader.snapshot()["provider"] == "available"
        assert reader.snapshot()["daily_used_nanos"] == 220

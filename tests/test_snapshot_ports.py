# ruff: noqa: F811
"""M17-C: the order tables are a snapshot of the shop port, re-read before every execution."""

import copy

import pytest
import sqlalchemy as sa

from test_copilot import copilot_app, drain  # noqa: F401
from test_platforms import STORE, approved_case, platforms, replacements  # noqa: F401

from decisionops.store import schema as db


class Shop:
    """A shop port double: the real answer, with edits applied on top."""

    def __init__(self, real, **edit):
        self.real, self.edit, self.calls = real, edit, 0

    def get_order(self, number):
        self.calls += 1
        if self.edit.get("down"):
            raise ConnectionError("unreachable")
        order = self.real.get_order(number)
        if order is None or self.edit.get("gone"):
            return None
        order = copy.deepcopy(order)
        for line in order["lines"]:
            if "quantity" in self.edit:
                line["quantity"] = self.edit["quantity"]
            if "price" in self.edit:
                line["unit_price_minor"] = self.edit["price"]
        if "extra_line" in self.edit:
            order["lines"].append(self.edit["extra_line"])
        return order


def run_executions(engine, times=6):
    from decisionops.agents.execution_worker import work_once

    for _ in range(times):
        work_once(engine)


def real_shop(c):
    from decisionops.platforms.fictional import FictionalShop

    return FictionalShop(c, STORE)


def case_order(c, case_id):
    return c.scalar(sa.select(db.cases.c.order_id).where(db.cases.c.id == case_id))


def snapshot_lines(c, order_id):
    return {
        r.variant_id: (r.quantity, r.unit_price_minor)
        for r in c.execute(sa.select(db.order_lines).where(db.order_lines.c.order_id == order_id))
    }


def test_an_unchanged_order_is_not_touched_and_a_change_is_written_once(platforms):
    from decisionops.platforms.snapshot import refresh_order

    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)
    with engine.begin() as c:
        order = case_order(c, case_id)
        before = snapshot_lines(c, order)
        real = real_shop(c)
        assert refresh_order(c, STORE, order, real)["changed"] is False
        edited = Shop(real, price=999_900)
        first = refresh_order(c, STORE, order, edited)
        assert first["changed"] and all(x["field"].startswith("line:") for x in first["changes"])
        assert snapshot_lines(c, order) != before
        assert all(price == 999_900 for _, price in snapshot_lines(c, order).values())
        assert refresh_order(c, STORE, order, edited)["changed"] is False  # no loop


def test_a_change_at_the_shop_makes_the_proposal_stale_before_execution(platforms, monkeypatch):
    from decisionops.domain.execution import execute
    from decisionops.platforms import client

    engine, api, _, _ = platforms
    case_id, operation = approved_case(engine, api, confirm=False)
    with engine.connect() as c:
        edited = Shop(real_shop(c), quantity=7)
    monkeypatch.setattr(
        client, "shop", lambda connection, store: Shop(real_shop(connection), quantity=7)
    )
    with engine.begin() as c:
        result = execute(c, case_id, operation)
    assert (
        result["status"] == "requires_reinvestigation" and result["execution_authorized"] is False
    )
    assert result["check"]["status"] == "order_changed_at_source"
    assert result["check"]["changes"]
    assert replacements(engine) == 0
    with engine.connect() as c:
        case = c.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one()
        assert case["status"] == "needs_review" and case["approval_id"] is None
        kinds = [
            r.kind
            for r in c.execute(sa.select(db.case_events).where(db.case_events.c.case_id == case_id))
        ]
        assert "approval_invalidated" in kinds
        assert c.scalar(sa.select(sa.func.count()).select_from(db.operations)) == 0
    assert edited  # the double was built from the real shop


def test_an_unreachable_shop_blocks_execution_and_changes_nothing(platforms, monkeypatch):
    from decisionops.domain.execution import execute
    from decisionops.platforms import client
    from decisionops.platforms.snapshot import SourceUnavailable

    engine, api, _, _ = platforms
    case_id, operation = approved_case(engine, api, confirm=False)
    monkeypatch.setattr(
        client, "shop", lambda connection, store: Shop(real_shop(connection), down=True)
    )
    with pytest.raises(SourceUnavailable):
        with engine.begin() as c:
            execute(c, case_id, operation)
    with engine.connect() as c:
        status = c.scalar(sa.select(db.cases.c.status).where(db.cases.c.id == case_id))
        assert status == "approved"
        assert c.scalar(sa.select(sa.func.count()).select_from(db.operations)) == 0
    assert replacements(engine) == 0


def test_an_order_deleted_at_the_shop_is_stale_too(platforms, monkeypatch):
    from decisionops.domain.execution import execute
    from decisionops.platforms import client

    engine, api, _, _ = platforms
    case_id, operation = approved_case(engine, api, confirm=False)
    monkeypatch.setattr(
        client, "shop", lambda connection, store: Shop(real_shop(connection), gone=True)
    )
    with engine.begin() as c:
        result = execute(c, case_id, operation)
    assert result["check"]["status"] == "order_changed_at_source"
    assert result["check"]["changes"][0]["field"] == "order"
    assert replacements(engine) == 0


def test_the_worker_pass_marks_a_waiting_proposal_stale_and_leaves_others(platforms, monkeypatch):
    from decisionops.platforms import client
    from decisionops.platforms.snapshot import refresh_open_cases

    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)
    with engine.begin() as c:
        assert refresh_open_cases(c, STORE) == 0  # nothing changed at the source
    monkeypatch.setattr(
        client, "shop", lambda connection, store: Shop(real_shop(connection), price=1)
    )
    with engine.begin() as c:
        assert refresh_open_cases(c, STORE) >= 1
    with engine.connect() as c:
        assert (
            c.scalar(sa.select(db.cases.c.status).where(db.cases.c.id == case_id)) == "needs_review"
        )
    with engine.begin() as c:
        assert refresh_open_cases(c, STORE) == 0  # the snapshot now matches; no repeat


def test_the_worker_pass_stops_quietly_when_the_shop_is_down(platforms, monkeypatch):
    from decisionops.platforms import client
    from decisionops.platforms.snapshot import refresh_open_cases

    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)
    monkeypatch.setattr(
        client, "shop", lambda connection, store: Shop(real_shop(connection), down=True)
    )
    with engine.begin() as c:
        assert refresh_open_cases(c, STORE) == 0
    with engine.connect() as c:
        assert c.scalar(sa.select(db.cases.c.status).where(db.cases.c.id == case_id)) == "approved"


def test_with_the_shop_on_mcp_the_execution_worker_writes_through_the_port(platforms, monkeypatch):
    from decisionops.platforms import client

    engine, api, shop, _ = platforms
    written = []
    original = shop.create_replacement

    def record(token):
        written.append(token)
        return original(token)

    monkeypatch.setattr(shop, "create_replacement", record)
    monkeypatch.setattr(client, "transport", lambda name: "mcp" if name == "shop" else "in-process")
    monkeypatch.setattr(client, "shop", lambda connection, store: shop)
    case_id, operation = approved_case(engine, api, confirm=True)
    run_executions(engine)
    assert len(written) == 1, "the replacement was created by the platform, not by DecisionOps"
    assert replacements(engine) == 1
    with engine.connect() as c:
        status = c.scalar(sa.select(db.cases.c.status).where(db.cases.c.id == case_id))
        assert status == "executed"
        assert c.scalar(sa.select(sa.func.count()).select_from(db.operations)) == 1


def test_with_the_shop_on_mcp_a_changed_order_never_reaches_the_platform_write(
    platforms, monkeypatch
):
    from decisionops.platforms import client

    engine, api, shop, _ = platforms
    written = []
    monkeypatch.setattr(shop, "create_replacement", lambda token: written.append(token))
    monkeypatch.setattr(client, "transport", lambda name: "mcp" if name == "shop" else "in-process")
    monkeypatch.setattr(client, "shop", lambda connection, store: shop)
    case_id, operation = approved_case(engine, api, confirm=True)
    monkeypatch.setattr(
        client, "shop", lambda connection, store: Shop(real_shop(connection), quantity=9)
    )
    run_executions(engine)
    assert written == [] and replacements(engine) == 0
    with engine.connect() as c:
        assert (
            c.scalar(sa.select(db.cases.c.status).where(db.cases.c.id == case_id)) == "needs_review"
        )

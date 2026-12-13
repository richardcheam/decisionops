# ruff: noqa: F811
"""M17-C: the order tables are a snapshot of the shop port, re-read before every execution."""

import copy

import pytest
import sqlalchemy as sa

from test_copilot import MANAGER, copilot_app, drain  # noqa: F401
from test_platforms import STORE, approved_case, platforms, replacements  # noqa: F401

from decisionops.store import schema as db


class Shop:
    """A shop port double: the real answer, with edits applied on top."""

    def __init__(self, real, **edit):
        self.real, self.edit, self.calls = real, edit, 0

    def __getattr__(self, name):  # the other port calls (stock) pass through unchanged
        return getattr(self.real, name)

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
        if "status" in self.edit:
            order["status"] = self.edit["status"]
        if "payment_status" in self.edit:
            order["payment"]["status"] = self.edit["payment_status"]
        if "address" in self.edit:
            order["shipping_address"] = {"address": self.edit["address"], "city": "Lyon"}
        if "compensation" in self.edit:
            order["compensations"].append(self.edit["compensation"])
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


def stale_with(platforms, monkeypatch, **edit):
    """Approve a case, change the order at the shop, try to execute. Returns (result, case_id)."""
    from decisionops.domain.execution import execute
    from decisionops.platforms import client
    from decisionops.platforms.snapshot import refresh_order

    engine, api, _, _ = platforms
    case_id, operation = approved_case(engine, api, confirm=False)
    with engine.begin() as c:  # the worker has already recorded the shop's current facts
        refresh_order(c, STORE, case_order(c, case_id), real_shop(c))
    monkeypatch.setattr(
        client, "shop", lambda connection, store: Shop(real_shop(connection), **edit)
    )
    with engine.begin() as c:
        result = execute(c, case_id, operation)
    return result, case_id


def assessment(engine, case_id):
    from decisionops.domain.cases import clock
    from decisionops.domain.read_tools import AssessmentRequest, read_assessment

    with engine.connect() as c:
        request = c.scalar(sa.select(db.cases.c.request).where(db.cases.c.id == case_id))
        return read_assessment(c, AssessmentRequest(**request), clock(c))


def fact(report, name):
    return report["facts"][name]


def test_the_port_contract_carries_status_payment_address_and_compensations(platforms):
    engine, _, shop, _ = platforms
    with engine.connect() as c:
        order = real_shop(c).get_order("FR-10501")
    assert order["status"] == "open"
    assert order["payment"]["status"] == "paid" and order["payment"]["amount_minor"] > 0
    assert order["shipping_address"]["city"] and order["compensations"] == []
    assert shop.get_order("FR-10501") == order  # the same over MCP


def test_a_cancelled_order_makes_the_proposal_stale_and_cannot_be_compensated(
    platforms, monkeypatch
):
    result, case_id = stale_with(platforms, monkeypatch, status="cancelled")
    assert result["status"] == "requires_reinvestigation"
    assert [x["field"] for x in result["check"]["changes"]] == ["status"]
    assert result["check"]["changes"][0]["after"] == "cancelled"
    assert replacements(platforms[0]) == 0
    report = assessment(platforms[0], case_id)
    assert fact(report, "paid") is False  # a cancelled order is not paid for compensation


def test_a_payment_status_change_makes_the_proposal_stale(platforms, monkeypatch):
    result, _ = stale_with(platforms, monkeypatch, payment_status="failed")
    assert result["status"] == "requires_reinvestigation"
    assert [x["field"] for x in result["check"]["changes"]] == ["payment"]
    assert result["check"]["changes"][0]["before"][0] == "paid"
    assert result["check"]["changes"][0]["after"][0] == "failed"
    assert replacements(platforms[0]) == 0


def test_an_address_change_makes_the_proposal_stale_and_is_listed(platforms, monkeypatch):
    result, case_id = stale_with(platforms, monkeypatch, address="9 rue Nouvelle")
    assert result["status"] == "requires_reinvestigation"
    change = result["check"]["changes"][0]
    assert change["field"] == "shipping_address" and change["after"][0] == "9 rue Nouvelle"
    with platforms[0].connect() as c:
        assert (
            c.scalar(
                sa.select(db.orders.c.shipping_address).where(
                    db.orders.c.id == case_order(c, case_id)
                )
            )
            == "9 rue Nouvelle"
        )
    assert replacements(platforms[0]) == 0


def test_a_formatting_only_address_difference_is_not_a_change(platforms):
    from decisionops.platforms.snapshot import refresh_order

    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)
    with engine.begin() as c:
        order = case_order(c, case_id)
        c.execute(
            db.orders.update().where(db.orders.c.id == order).values(shipping_address="12 Rue Test")
        )
        shouted = Shop(real_shop(c), address="  12   RUE TEST ")
        # the double's city is "Lyon": align the stored city so only formatting differs
        c.execute(db.orders.update().where(db.orders.c.id == order).values(shipping_city="Lyon"))
        assert refresh_order(c, STORE, order, shouted)["changed"] is False


BACK_OFFICE = {
    "id": "SHOPIFY-REFUND-77",
    "kind": "refund",
    "created_at": "2026-12-01T10:00:00+00:00",
}


def test_a_refund_made_at_the_shop_after_approval_blocks_the_second_refund(platforms, monkeypatch):
    engine, api, _, _ = platforms
    from decisionops.platforms.fictional import FictionalShop

    with engine.connect() as c:
        lines = FictionalShop(c, STORE).get_order("FR-10501")["lines"]
    refund = {
        **BACK_OFFICE,
        "lines": [{"variant_id": x["variant_id"], "quantity": x["quantity"]} for x in lines],
    }
    result, case_id = stale_with(platforms, monkeypatch, compensation=refund)
    assert result["status"] == "requires_reinvestigation"
    assert [x["field"] for x in result["check"]["changes"]] == ["compensation:SHOPIFY-REFUND-77"]
    assert replacements(engine) == 0
    with engine.connect() as c:
        recorded = (
            c.execute(
                sa.select(db.resolutions).where(db.resolutions.c.shop_ref == "SHOPIFY-REFUND-77")
            )
            .mappings()
            .all()
        )
        assert recorded and all(
            r["kind"] == "refund" and r["operation_id"] is None for r in recorded
        )
    report = assessment(engine, case_id)
    assert fact(report, "no_previous_compensation") is False  # the shop's refund counts
    # Asking again changes nothing: the compensation is recorded once.
    from decisionops.platforms.snapshot import refresh_order

    with engine.begin() as c:
        again = Shop(real_shop(c), compensation=refund)
        assert refresh_order(c, STORE, case_order(c, case_id), again)["changed"] is False
        count = c.scalar(
            sa.select(sa.func.count())
            .select_from(db.resolutions)
            .where(db.resolutions.c.shop_ref == "SHOPIFY-REFUND-77")
        )
    assert count == len(recorded)


def test_what_decisionops_created_is_not_counted_twice(platforms):
    from decisionops.platforms.snapshot import refresh_order

    engine, api, _, _ = platforms
    case_id, operation = approved_case(engine, api, confirm=True)
    run_executions(engine)
    assert replacements(engine) == 1
    with engine.begin() as c:
        order = case_order(c, case_id)
        before = c.scalar(
            sa.select(sa.func.count())
            .select_from(db.resolutions)
            .where(db.resolutions.c.order_id == order)
        )
        shop = real_shop(c)
        entries = shop.get_order("FR-10501")["compensations"]
        assert [e["id"] for e in entries] == [operation]  # the shop reports our operation id
        assert refresh_order(c, STORE, order, shop)["changed"] is False
        after = c.scalar(
            sa.select(sa.func.count())
            .select_from(db.resolutions)
            .where(db.resolutions.c.order_id == order)
        )
    assert before == after


def test_compensations_made_at_the_shop_count_for_the_repeat_claimer_rule(platforms):
    from decisionops.platforms.snapshot import refresh_order

    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)
    with engine.begin() as c:
        order = case_order(c, case_id)
        owner = c.scalar(
            sa.select(db.customer_orders.c.customer_id).where(
                db.customer_orders.c.order_id == order
            )
        )
        siblings = list(
            c.execute(
                sa.select(db.orders.c.id, db.orders.c.display_number)
                .join(db.customer_orders, db.customer_orders.c.order_id == db.orders.c.id)
                .where(db.customer_orders.c.customer_id == owner, db.orders.c.id != order)
                .order_by(db.orders.c.id)
            )
        )
        assert len(siblings) >= 2, "the demo customer has other orders"
        before = fact(assessment_in(c, case_id), "no_repeat_claimer")
        for n, (sibling, number) in enumerate(siblings[:2]):
            variant = c.scalar(
                sa.select(db.order_lines.c.variant_id)
                .where(db.order_lines.c.order_id == sibling)
                .order_by(db.order_lines.c.variant_id)
            )
            entry = {
                "id": f"BACK-{n}",
                "kind": "refund",
                "created_at": clock_iso(c),
                "lines": [{"variant_id": variant, "quantity": 1}],
            }

            class OneOrder(Shop):
                def get_order(self, number, entry=entry):
                    found = super().get_order(number)
                    found["compensations"] = [entry]
                    return found

            refresh_order(c, STORE, sibling, OneOrder(real_shop(c)))
        after = assessment_in(c, case_id)
    assert before is True
    assert fact(after, "no_repeat_claimer") is False  # two refunds at the shop in 90 days


def clock_iso(c):
    from decisionops.domain.cases import clock

    return clock(c).isoformat()


def assessment_in(c, case_id):
    from decisionops.domain.cases import clock
    from decisionops.domain.read_tools import AssessmentRequest, read_assessment

    request = c.scalar(sa.select(db.cases.c.request).where(db.cases.c.id == case_id))
    return read_assessment(c, AssessmentRequest(**request), clock(c))


def test_a_compensation_the_database_guard_refuses_is_still_reported(platforms):
    from decisionops.platforms.snapshot import refresh_order

    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)
    with engine.begin() as c:
        order = case_order(c, case_id)
        variant, quantity = next(iter(snapshot_lines(c, order).items()))
        too_much = {
            "id": "BACK-BIG",
            "kind": "refund",
            "created_at": clock_iso(c),
            "lines": [{"variant_id": variant, "quantity": quantity[0] + 5}],
        }
        shop = Shop(real_shop(c), compensation=too_much)
        first = refresh_order(c, STORE, order, shop)
        again = refresh_order(c, STORE, order, shop)
    assert first["changed"] and first["unsynced_removals"] == ["compensation:BACK-BIG"]
    assert again["changed"], "stays reported until a person reconciles it"


def test_compensation_keys_count_one_per_shop_reference():
    from datetime import datetime, timezone

    from decisionops.domain.repeat_claims import compensation_keys

    now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    rows = [
        {"id": "SHOP-A-v1", "shop_ref": "A", "operation_id": None, "created_at": now},
        {"id": "SHOP-A-v2", "shop_ref": "A", "operation_id": None, "created_at": now},
        {"id": "RES-OP-1-v1", "shop_ref": None, "operation_id": "OP-1", "created_at": now},
    ]
    assert compensation_keys(rows, now, 90) == {"A", "OP-1"}


def test_a_replacement_ships_to_the_address_the_shop_holds_at_execution(platforms):
    engine, api, _, _ = platforms
    case_id, operation = approved_case(engine, api, confirm=False)
    with engine.begin() as c:
        c.execute(
            db.orders.update()
            .where(db.orders.c.id == case_order(c, case_id))
            .values(shipping_address="12 Rue Test", shipping_city="Lyon")
        )
    api.post(f"/api/cases/{case_id}/execute", headers=MANAGER, json={"operation_id": operation})
    run_executions(engine)
    with engine.connect() as c:
        held = real_shop(c).get_order("FR-10501")["shipping_address"]
        ship_to = c.execute(sa.select(db.replacement_orders)).mappings().one()
        assert (ship_to["ship_to_address"], ship_to["ship_to_city"]) == (
            held["address"],
            held["city"],
        )
        assert held["address"] == "12 Rue Test"
        executed = c.execute(
            sa.select(db.case_events.c.details).where(
                db.case_events.c.case_id == case_id, db.case_events.c.kind == "executed"
            )
        ).scalar_one()
    assert executed["ship_to"] == ["12 Rue Test", "Lyon"]


class Unmapped(Shop):
    """A shop adapter that maps lines and a few fields but declares less than the contract."""

    def __init__(self, real, omit):
        super().__init__(real)
        self.omit = omit

    def get_order(self, number):
        order = copy.deepcopy(super().get_order(number))
        for field in self.omit:
            order.pop("compensations" if field == "compensations" else field, None)
        order["supports"] = [s for s in order["supports"] if s not in self.omit]
        return order


def policy_view(engine, case_id, unmapped=None, monkeypatch=None):
    """What the approval policy (switched On) decides for a case's proposal."""
    from decisionops.domain.cases import clock
    from decisionops.domain.investigations import load_proposal
    from decisionops.platforms import client
    from decisionops.store.approval_automation import policy_disposition
    from decisionops.store.approval_settings import current

    if unmapped:
        monkeypatch.setattr(
            client, "shop", lambda connection, store: Unmapped(real_shop(connection), unmapped)
        )
    with engine.connect() as c:
        case = dict(c.execute(sa.select(db.cases).where(db.cases.c.id == case_id)).mappings().one())
        policy = {**current(c, STORE), "mode": "on"}
        proposal = load_proposal(c, case["proposal_id"])
        return policy_disposition(c, case, policy, proposal, clock(c))


def test_an_adapter_that_omits_compensations_is_manual_only(platforms, monkeypatch):
    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)
    baseline = policy_view(engine, case_id)
    assert baseline["reason"] != "check_unavailable", baseline
    blocked = policy_view(engine, case_id, ["compensations"], monkeypatch)
    assert blocked["decision"] == "manual" and blocked["reason"] == "check_unavailable"
    assert blocked["unavailable"] == ["compensations"]


@pytest.mark.parametrize("omit", [["status"], ["payment"], ["compensations", "payment"]])
def test_each_safety_check_fails_closed_on_its_own(platforms, monkeypatch, omit):
    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)
    blocked = policy_view(engine, case_id, omit, monkeypatch)
    assert blocked["decision"] == "manual" and blocked["unavailable"] == omit


def test_an_adapter_that_declares_nothing_or_is_down_is_treated_as_unmapped(platforms, monkeypatch):
    from decisionops.platforms import client
    from decisionops.platforms.snapshot import SAFETY_CHECKS, unavailable_checks

    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)

    class Silent:  # an older adapter: lines only, no `supports`
        def get_order(self, number):
            return {"lines": [], "currency": "EUR"}

    with engine.connect() as c:
        order = case_order(c, case_id)
        assert unavailable_checks(c, order, Silent()) == list(SAFETY_CHECKS)
        assert unavailable_checks(c, order, Shop(real_shop(c), down=True)) == list(SAFETY_CHECKS)
        assert unavailable_checks(c, order, real_shop(c)) == []
    monkeypatch.setattr(client, "shop", lambda connection, store: Silent())
    assert policy_view(engine, case_id)["reason"] == "check_unavailable"


def test_staff_see_one_line_naming_the_unavailable_check_in_the_copilot_and_on_the_page(
    platforms, monkeypatch
):
    from decisionops.chat.copilot import proposal_card
    from decisionops.platforms import client
    from decisionops.platforms.snapshot import unavailable_notice

    engine, api, _, _ = platforms
    case_id, _ = approved_case(engine, api, confirm=False)
    with engine.connect() as c:
        assert proposal_card(c, case_id, "approver")["notice"] is None
    monkeypatch.setattr(
        client,
        "shop",
        lambda connection, store: Unmapped(real_shop(connection), ["compensations"]),
    )
    with engine.connect() as c:
        card = proposal_card(c, case_id, "approver")
    assert card["notice"] == unavailable_notice(["compensations"])
    assert "refunds and replacements already made at the shop" in card["notice"]
    assert "needs a person" in card["notice"]
    # the same card backs the Copilot, the agent MCP get_case and the approval page
    page = api.get(f"/api/copilot/cases/{case_id}", headers=MANAGER).json()["cards"]
    proposal = next(x for x in page if x["type"] == "proposal")
    assert proposal["notice"] == card["notice"]

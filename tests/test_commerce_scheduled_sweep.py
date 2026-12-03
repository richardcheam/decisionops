"""Simulate the clock through detection, approval, filing, and cost recovery."""

from datetime import timedelta

from tests.test_commerce_batches import batch_app  # noqa: F401


def test_sweep_notifies_owner_and_only_staff_file_the_exact_claim(batch_app):  # noqa: F811
    import sqlalchemy as sa

    from decisionops.agents.investigation_worker import work_once
    from decisionops.domain.cases import clock
    from decisionops.store import schema as db
    from decisionops.store.approval_automation import advance
    from decisionops.store.approval_settings import DEFAULT_RULES, save
    from decisionops.store.delivery import ingest_event
    from decisionops.store.scheduled_sweep import run

    engine, api, other = batch_app
    store = "demo-store"
    manager = ("batch-manager", "fictional-manager-only")
    with engine.begin() as c:
        now = clock(c)
        assert run(c, engine, store, "mock-specialists", now=now)["cases"] == 0
        order, parcel, number = c.execute(
            sa.select(db.orders.c.id, db.delivery_parcels.c.shipment_id, db.orders.c.display_number)
            .join(db.delivery_parcels, db.delivery_parcels.c.order_id == db.orders.c.id)
            .join(db.shipments, db.shipments.c.id == db.delivery_parcels.c.shipment_id)
            .join(db.order_lines, db.order_lines.c.order_id == db.orders.c.id)
            .where(
                db.orders.c.display_number >= "#FR-10513",
                db.shipments.c.carrier_status == "in_transit",
                db.order_lines.c.unit_price_minor <= 3000,
            )
            .order_by(db.orders.c.id)
            .limit(1)
        ).one()
        c.execute(
            db.delivery_parcels.update()
            .where(db.delivery_parcels.c.shipment_id == parcel)
            .values(promised_at=now - timedelta(hours=1))
        )
        ingest_event(
            c,
            store,
            parcel,
            "fictional-carrier",
            "new-loss",
            "lost",
            now - timedelta(seconds=1),
            {},
            verified=True,
            now=now,
        )
        assert run(c, engine, store, "mock-specialists", now=now)["ran"] is False
        later = now + timedelta(minutes=15)
        result = run(c, engine, store, "mock-specialists", now=later)
        assert result["cases"] == result["notified"] == 1
        assert run(c, engine, store, "mock-specialists", now=later, force=True)["cases"] == 0
        case_id = c.scalar(sa.select(db.cases.c.id).where(db.cases.c.order_id == order))
        notices = db.customer_notifications
        notice = c.execute(
            sa.select(notices.c.body, notices.c.customer_id).where(notices.c.case_id == case_id)
        ).all()
        owner = c.scalar(
            sa.select(db.customer_orders.c.customer_id).where(
                db.customer_orders.c.order_id == order
            )
        )
        proactive = [row for row in notice if "noticed a problem" in row.body]
        assert len(proactive) == 1 and proactive[0].customer_id == owner
        assert number in proactive[0].body
        save(
            c,
            store,
            "manager",
            "on",
            {**DEFAULT_RULES, "undo_minutes": 1},
            0,
            "Isolated scheduled sweep acceptance",
        )

    work_once(engine)
    with engine.begin() as c:
        assert advance(c, store, later)["decision"] == "approve"
        assert advance(c, store, later + timedelta(minutes=1))["status"] == "confirmed"

    path = "/api/cases/" + case_id + "/carrier-claim"
    assert api.get(path).status_code == 401
    assert other.get(path, auth=manager).status_code == 404
    response = api.get(path, auth=manager)
    assert response.status_code == 200, response.text
    draft = response.json()["draft"]
    assert draft["order_number"] == number
    assert response.json()["receipt"] is None
    conversation = api.post("/api/conversations", auth=manager, json={}).json()
    chat = "/api/conversations/" + conversation["id"]
    assert api.post(chat + "/select", auth=manager, json={"case_id": case_id}).status_code == 200
    reply = api.post(
        chat + "/messages",
        auth=manager,
        json={"message": "File the carrier claim", "request_id": "claim-chat-read"},
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["intent"] == "carrier_claim"
    assert api.get(path, auth=manager).json()["receipt"] is None
    assert api.post(path, auth=manager, json={"content_hash": "0" * 64}).status_code == 409
    draft_request = {"content_hash": draft["content_hash"]}
    response = api.post(path, auth=manager, json=draft_request)
    assert response.status_code == 200, response.text
    assert response.json()["receipt"]["status"] == "accepted"
    assert api.post(path, auth=manager, json=draft_request).json() == response.json()
    metrics = api.get("/api/operations", auth=manager).json()
    assert metrics["detected_before_contact"] == metrics["auto_resolved"] == 1
    assert metrics["claims_filed"] == metrics["claims_accepted"] == 1
    assert metrics["recovered_minor"] == draft["amount_minor"]
    assert other.get("/api/operations", auth=manager).json()["claims_filed"] == 0
    # Opt-in evaluation artifact for this specific simulated business journey.
    import json
    import os
    from pathlib import Path

    if path := os.environ.get("DECISIONOPS_SWEEP_METRICS_FILE"):
        Path(path).write_text(json.dumps({**metrics, "new_cases": result["cases"]}) + "\n")


def test_damage_claim_rechecks_the_carrier_acknowledgement(batch_app):  # noqa: F811
    import sqlalchemy as sa

    from decisionops.domain.cases import clock, open_case, verify_resolution_claim
    from decisionops.domain.read_tools import AssessmentRequest
    from decisionops.store import schema as db
    from decisionops.store.delivery import ingest_event

    engine, api, _ = batch_app
    store = "demo-store"
    manager = ("batch-manager", "fictional-manager-only")
    with engine.begin() as c:
        order, parcel, sku = c.execute(
            sa.select(
                db.orders.c.id, db.delivery_parcels.c.shipment_id, db.order_lines.c.variant_id
            )
            .join(db.delivery_parcels, db.delivery_parcels.c.order_id == db.orders.c.id)
            .join(db.shipments, db.shipments.c.id == db.delivery_parcels.c.shipment_id)
            .join(db.order_lines, db.order_lines.c.order_id == db.orders.c.id)
            .where(
                db.orders.c.display_number >= "#FR-10513",
                db.shipments.c.carrier_status == "delivered",
            )
            .limit(1)
        ).one()
        case = open_case(c, AssessmentRequest(order, parcel, {sku: 1}))
        verify_resolution_claim(c, case["id"], "damaged", "manager", photo_reference="fixture")
    path = "/api/cases/" + case["id"] + "/carrier-claim"
    pending = api.get(path, auth=manager).json()["draft"]
    assert pending["carrier_confirmed"] is None
    with engine.begin() as c:
        now = clock(c)
        ingest_event(
            c,
            store,
            parcel,
            "fictional-carrier",
            "damage-acknowledgement",
            "delivered",
            now,
            {"carrier_responsible_for_damage": True},
            verified=True,
            now=now,
        )
    assert (
        api.post(path, auth=manager, json={"content_hash": pending["content_hash"]}).status_code
        == 409
    )
    updated = api.get(path, auth=manager).json()["draft"]
    assert updated["carrier_confirmed"] is True
    receipt = api.post(path, auth=manager, json={"content_hash": updated["content_hash"]})
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["receipt"]["recovered_minor"] == updated["amount_minor"]

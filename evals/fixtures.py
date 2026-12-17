"""Translate frozen scenario inputs into the Commerce PostgreSQL schema."""

from datetime import UTC, datetime, timedelta

from decisionops.domain.cases import open_case, verify_resolution_claim
from decisionops.domain.read_tools import AssessmentRequest
from decisionops.store import schema as db
from decisionops.store.delivery import SimulatedCarrier

ANCHOR = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
STORE = "eval-store"
ORDER = "eval-order"
PARCEL = "eval-parcel"
ITEM = "canvas-tote"


def populate(connection, setup):
    policy_id = "eval-policy"
    connection.execute(
        db.policies.insert().values(
            id=policy_id,
            store_id=STORE,
            version=1,
            allow_confirmed_loss=setup["policy"] != "denies",
            max_units=3,
            carrier_max_age_seconds=86400,
        )
    )
    connection.execute(
        db.orders.insert().values(
            id=ORDER,
            store_id=STORE,
            policy_id=policy_id,
            currency="EUR",
            resolution_history_complete=setup["history"] != "incomplete",
            display_number="#FR-19999",
            contact_email="eval-customer@guest.example.test",
        )
    )
    quantities = {ITEM: 2 if setup["history"] == "partial" else setup.get("units", 1)}
    if setup["claim"] == "missing_item":
        quantities["linen-shirt"] = 1
    connection.execute(
        db.order_lines.insert(),
        [
            {
                "order_id": ORDER,
                "variant_id": sku,
                "quantity": qty,
                "unit_price_minor": setup.get("unit_price_minor", 2500),
            }
            for sku, qty in quantities.items()
        ],
    )
    if setup["payment"] != "missing":
        connection.execute(
            db.payments.insert().values(
                order_id=ORDER,
                status="pending" if setup["payment"] == "unpaid" else "paid",
                currency="EUR",
                amount_minor=setup.get("unit_price_minor", 2500) * sum(quantities.values())
                - int(setup["payment"] == "conflicting"),
            )
        )
    connection.execute(
        db.shipments.insert().values(
            id=PARCEL,
            order_id=ORDER,
            fulfilment_status="shipped",
            carrier_status="unknown",
            carrier_observed_at=ANCHOR,
        )
    )
    if setup["fulfilment"] != "partial":
        connection.execute(
            db.shipment_lines.insert(),
            [
                {"order_id": ORDER, "shipment_id": PARCEL, "variant_id": sku, "quantity": qty}
                for sku, qty in quantities.items()
            ],
        )
    connection.execute(
        db.delivery_parcels.insert().values(
            store_id=STORE,
            order_id=ORDER,
            shipment_id=PARCEL,
            city="Paris",
            dispatch_origin="Lyon",
            dispatched_at=ANCHOR - timedelta(days=5),
            promised_at=ANCHOR - timedelta(days=2),
        )
    )

    carrier = SimulatedCarrier()
    status = setup["carrier"]
    events = (
        ("lost", "delivered")
        if status == "conflict"
        else (
            {"fresh_lost": "lost", "stale_lost": "lost", "outage": "in_transit"}.get(
                status, status
            ),
        )
    )
    for kind in events:
        carrier.ingest(
            connection,
            STORE,
            shipment_id=PARCEL,
            source="fixture-carrier",
            external_id="eval-" + kind,
            status=kind,
            event_at=ANCHOR - (timedelta(days=2) if status == "stale_lost" else timedelta(hours=1)),
            original={},
            verified=True,
            now=ANCHOR,
        )
    if status == "outage":
        carrier.set_available(connection, STORE, PARCEL, False, ANCHOR)

    if setup["history"] in {"prior_replacement", "partial"}:
        connection.execute(
            db.resolutions.insert().values(
                id="eval-prior-compensation",
                order_id=ORDER,
                variant_id=ITEM,
                quantity=quantities[ITEM] if setup["history"] == "prior_replacement" else 1,
                kind="refund",
            )
        )
    if setup["stock"] != "missing":
        connection.execute(
            db.inventory.insert(),
            [
                {
                    "store_id": STORE,
                    "variant_id": sku,
                    "on_hand": 10 if setup["stock"] == "available" else 0,
                    "reserved": 0,
                }
                for sku in quantities
            ],
        )

    parcel_id = PARCEL
    if setup["fulfilment"] == "wrong_shipment":
        connection.execute(
            db.orders.insert().values(
                id="foreign-order",
                store_id=STORE,
                policy_id=policy_id,
                currency="EUR",
                resolution_history_complete=True,
            )
        )
        parcel_id = "foreign-parcel"
        connection.execute(
            db.shipments.insert().values(
                id=parcel_id,
                order_id="foreign-order",
                fulfilment_status="shipped",
                carrier_status="lost",
                carrier_observed_at=ANCHOR,
            )
        )
    items = {ITEM: quantities[ITEM]} if setup["claim"] == "missing_item" else quantities
    if setup["fulfilment"] == "wrong_variant":
        items = {"leather-pouch": 1}
    request = AssessmentRequest(ORDER, parcel_id, items)
    case = open_case(connection, request, ANCHOR)
    if setup["claim"] in {"damaged", "wrong_item", "missing_item"} and parcel_id == PARCEL:
        # What the product records when a customer reports this kind of claim (decisionops/store/delivery.py
        # record_claim), whether or not staff verify it afterwards.
        connection.execute(
            db.delivery_claims.insert().values(
                id="CLAIM-eval",
                store_id=STORE,
                shipment_id=PARCEL,
                claim_type=setup["claim"],
                source="fixture",
                message="Fictional customer claim.",
                urgent=False,
                created_at=ANCHOR,
            )
        )
    if setup["staff_verified"] and setup["claim"] in {"damaged", "wrong_item", "missing_item"}:
        verify_resolution_claim(
            connection,
            case["id"],
            setup["claim"],
            "fictional-evaluator",
            photo_reference="fictional-photo" if setup["claim"] == "damaged" else None,
        )
    return case["id"], request

"""Map preserved, hash-checked business fixtures into independent oracle inputs."""

from hashlib import sha256
import json
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1] / "data/commerce/adaptive-evaluation-v1"


def historical_cases():
    payload = (ROOT / "manifest.json").read_bytes()
    if sha256(payload).hexdigest() != (ROOT / "manifest.sha256").read_text().split()[0]:
        raise ValueError("Historical manifest digest changed")
    return json.loads(payload)["scenarios"]


def source_rows(connection, request, anchor):
    key = {"order": request["order_id"], "shipment": request["shipment_id"]}
    order = connection.execute(
        text("SELECT resolution_history_complete, policy_id, store_id FROM orders WHERE id=:order"),
        key,
    ).one()
    key.update(store=order.store_id, policy=order.policy_id)
    ordered = dict(
        connection.execute(
            text("SELECT variant_id, quantity FROM order_lines WHERE order_id=:order"), key
        )
        .tuples()
        .all()
    )
    shipment = connection.execute(
        text(
            "SELECT carrier_status, carrier_observed_at FROM shipments WHERE id=:shipment AND order_id=:order"
        ),
        key,
    ).one_or_none()
    shipped = dict(
        connection.execute(
            text(
                "SELECT variant_id, quantity FROM shipment_lines WHERE shipment_id=:shipment AND order_id=:order"
            ),
            key,
        )
        .tuples()
        .all()
    )
    compensated = dict(
        connection.execute(
            text(
                "SELECT variant_id, sum(quantity) FROM resolutions WHERE order_id=:order GROUP BY variant_id"
            ),
            key,
        )
        .tuples()
        .all()
    )
    stock = dict(
        connection.execute(
            text("SELECT variant_id, on_hand-reserved FROM inventory WHERE store_id=:store"), key
        )
        .tuples()
        .all()
    )
    return {
        "shipment_bound": shipment is not None,
        "ordered": ordered,
        "shipped": shipped,
        "payment": connection.scalar(
            text("SELECT status FROM payments WHERE order_id=:order"), key
        ),
        "stock": stock,
        "policy": connection.scalar(
            text("SELECT allow_confirmed_loss FROM policy_versions WHERE id=:policy"), key
        ),
        "history_complete": order.resolution_history_complete,
        "compensation": compensated,
        "carrier": shipment.carrier_status if shipment else None,
        "fresh": bool(
            shipment and 0 <= (anchor - shipment.carrier_observed_at).total_seconds() <= 86400
        ),
    }

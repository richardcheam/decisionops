"""The fictional Maison Paris shop and demo carrier, implementing the platform ports.

Ports (what any platform adapter maps; see docs/architecture.md):

shop     get_order(number), get_stock(variants)                     reads
         create_replacement(token), create_refund(token)            gated writes
         send_message(token, text)                                  gated write
carrier  tracking_events(shipment_id)                               read
         file_claim(token)                                          gated write

Each adapter is bound to one database transaction. Writes reuse the existing domain
functions after the token checks, so the platform layer adds no business logic.
"""

import sqlalchemy as sa

from decisionops.platforms import tokens
from decisionops.store import schema as db


SUPPORTS = ("status", "payment", "shipping_address", "compensations")


class FictionalShop:
    def __init__(self, connection, store):
        self.c, self.store = connection, store

    def get_order(self, number):
        number = number if number.startswith("#") else "#" + number
        order = (
            self.c.execute(
                sa.select(db.orders).where(
                    db.orders.c.store_id == self.store, db.orders.c.display_number == number
                )
            )
            .mappings()
            .one_or_none()
        )
        if order is None:
            return None
        customer = self.c.execute(
            sa.select(db.customers.c.display_name)
            .join(db.customer_orders, db.customer_orders.c.customer_id == db.customers.c.id)
            .where(
                db.customer_orders.c.order_id == order["id"], db.customers.c.store_id == self.store
            )
            .order_by(db.customers.c.id)
            .limit(1)
        ).scalar()
        lines = self.c.execute(
            sa.select(
                db.order_lines.c.variant_id,
                db.order_lines.c.quantity,
                db.order_lines.c.unit_price_minor,
            )
            .where(db.order_lines.c.order_id == order["id"])
            .order_by(db.order_lines.c.variant_id)
        ).mappings()
        payment = (
            self.c.execute(sa.select(db.payments).where(db.payments.c.order_id == order["id"]))
            .mappings()
            .one_or_none()
        )
        parcel = (
            self.c.execute(
                sa.select(db.delivery_parcels.c.delivery_address, db.delivery_parcels.c.city)
                .where(db.delivery_parcels.c.order_id == order["id"])
                .order_by(db.delivery_parcels.c.shipment_id)
                .limit(1)
            )
            .mappings()
            .one_or_none()
        )
        address = order["shipping_address"] or (parcel and parcel["delivery_address"])
        city = order["shipping_city"] or (parcel and parcel["city"])
        return {
            "order_id": order["id"],
            "number": order["display_number"].removeprefix("#"),
            "status": order["status"],
            "currency": order["currency"],
            "customer": customer,
            "contact_email": order["contact_email"],
            "lines": [dict(line) for line in lines],
            "payment": payment
            and {
                "status": payment["status"],
                "amount_minor": payment["amount_minor"],
                "currency": payment["currency"],
            },
            "shipping_address": {"address": address, "city": city} if address or city else None,
            "compensations": self._compensations(order["id"]),
            # The safety fields this adapter maps. A platform that leaves one out must not list
            # it: DecisionOps then fails closed (manual approval only) for the store.
            "supports": list(SUPPORTS),
        }

    def _compensations(self, order_id):
        """Refunds and replacements recorded for the order, one entry per compensation.

        The id is what a platform calls it: our operation id for something DecisionOps created
        (the platform stores it as the idempotency reference), the shop's own reference for
        something made in its back office. DecisionOps deduplicates on this id.
        """
        grouped = {}
        for row in self.c.execute(
            sa.select(db.resolutions)
            .where(db.resolutions.c.order_id == order_id)
            .order_by(db.resolutions.c.id)
        ).mappings():
            key = row["operation_id"] or row["shop_ref"] or row["id"]
            entry = grouped.setdefault(
                key,
                {
                    "id": key,
                    "kind": row["kind"],
                    "created_at": row["created_at"].isoformat() if row["created_at"] else None,
                    "lines": [],
                },
            )
            entry["lines"].append({"variant_id": row["variant_id"], "quantity": row["quantity"]})
        return list(grouped.values())

    def get_stock(self, variants):
        rows = self.c.execute(
            sa.select(
                db.inventory.c.variant_id, db.inventory.c.on_hand - db.inventory.c.reserved
            ).where(db.inventory.c.store_id == self.store, db.inventory.c.variant_id.in_(variants))
        ).all()
        return {variant: available for variant, available in rows}

    def _execute(self, token, action):
        from decisionops.domain.execution import execute

        claims = tokens.verify(token, kind="execute")
        if claims["store"] != self.store or claims["action"] != action:
            raise tokens.WriteRefused("Write token is for another store or action")
        current = tokens.confirmed_execution(
            self.c, self.store, claims["case_id"], claims["operation_id"]
        )
        if any(current[key] != claims[key] for key in current):
            raise tokens.WriteRefused("The case changed after the write was authorised")
        policy = current["actor"] if current["actor"].startswith("policy:") else None
        result = execute(
            self.c,
            claims["case_id"],
            claims["operation_id"],
            policy_actor=policy,
            check_source=False,  # this adapter is the source
        )
        return {"operation_id": claims["operation_id"], "status": result["status"]}

    def create_replacement(self, token):
        return self._execute(token, "replace")

    def create_refund(self, token):
        return self._execute(token, "refund")

    def send_message(self, token, text):
        from decisionops.chat.customer_updates import send_staff_reply

        claims = tokens.verify(token, kind="message")
        if claims["store"] != self.store or claims["text_sha256"] != tokens.text_hash(text):
            raise tokens.WriteRefused("The message differs from the one the person sent")
        return send_staff_reply(
            self.c, self.store, claims["case_id"], text, claims["request_id"], claims["actor"]
        )


class DemoCarrier:
    def __init__(self, connection, store):
        self.c, self.store = connection, store

    def tracking_events(self, shipment_id):
        from decisionops.store.delivery import timeline

        return [
            {
                "status": row["status"],
                "event_at": row["event_at"].isoformat(),
                "verified": bool(row["verified"]),
            }
            for row in timeline(self.c, self.store, shipment_id)
        ]

    def proof_of_delivery(self, shipment_id):
        """The carrier's proof of delivery (photo, signature, location), or None."""
        import base64

        from decisionops.store.delivery import _parcel

        _parcel(self.c, self.store, shipment_id)
        row = (
            self.c.execute(
                sa.select(db.carrier_proofs).where(db.carrier_proofs.c.shipment_id == shipment_id)
            )
            .mappings()
            .first()
        )
        if row is None:
            return None

        def encoded(value):
            return base64.b64encode(bytes(value)).decode("ascii") if value else None

        located = row["latitude"] is not None
        return {
            "delivered_at": row["delivered_at"].isoformat(),
            "photo": encoded(row["photo"]),
            "signature": encoded(row["signature"]),
            "location": {
                "latitude": row["latitude"],
                "longitude": row["longitude"],
                "label": row["location_label"],
            }
            if located
            else None,
        }

    def file_claim(self, token):
        from decisionops.store.carrier_claims import file_claim

        claims = tokens.verify(token, kind="claim")
        if claims["store"] != self.store:
            raise tokens.WriteRefused("Write token is for another store")
        return file_claim(
            self.c, self.store, claims["case_id"], claims["content_hash"], claims["actor"]
        )

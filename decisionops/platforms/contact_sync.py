"""Copy the shop's contact email for open cases' guest orders into `orders.contact_email`.

The repeat-claimer condition matches a guest's history by normalised email (an order with no
account link has no other identity). The email comes from the shop port, never from a model or
from staff. Only an empty value is filled: a stored value is never overwritten, and a platform
that has no email, or an unreachable one, leaves the order as it was (identity unknown, so a
person decides).
"""

import logging

import sqlalchemy as sa

from decisionops.domain.repeat_claims import normalise_email
from decisionops.store import schema as db

log = logging.getLogger(__name__)


def sync_contact_emails(connection, store, shop=None, limit=20):
    """Fill missing contact emails of guest orders that have a case. Returns how many."""
    from decisionops.platforms import client

    rows = connection.execute(
        sa.select(db.orders.c.id, db.orders.c.display_number)
        .where(
            db.orders.c.store_id == store,
            db.orders.c.contact_email.is_(None),
            db.orders.c.display_number.is_not(None),
            db.orders.c.id.in_(sa.select(db.cases.c.order_id)),
            ~db.orders.c.id.in_(sa.select(db.customer_orders.c.order_id)),
        )
        .order_by(db.orders.c.id)
        .limit(limit)
    ).all()
    filled = 0
    for order_id, number in rows:
        try:
            order = (shop or client.shop(connection, store)).get_order(number)
        except Exception:  # an unreachable platform must not stop the worker
            log.warning("shop order read failed for a guest contact sync", exc_info=True)
            break
        email = (order or {}).get("contact_email")
        if normalise_email(email):
            connection.execute(
                db.orders.update()
                .where(db.orders.c.id == order_id, db.orders.c.contact_email.is_(None))
                .values(contact_email=email.strip()[:254])
            )
            filled += 1
    return filled

"""Customer-level repeat-claimer rule: too many compensations in a window means a person decides.

The order-level condition (`no_previous_compensation`) only looks at the order in question.
This one looks at the customer's other orders as well. Counting is plain code over recorded
resolutions; no model takes part.
"""

from datetime import timedelta

DEFAULT_LIMIT = 2
DEFAULT_WINDOW_DAYS = 90


def dated(rows, operation_dates):
    """Give each resolution its date: its own, else its operation's completion time."""
    return [
        {**row, "created_at": row.get("created_at") or operation_dates.get(row.get("operation_id"))}
        for row in rows
    ]


def compensation_keys(rows, now, window_days):
    """Distinct compensations dated inside the window.

    One per operation, or per shop reference for one made at the shop (a back-office refund).

    A resolution with no recorded date counts as recent: an unknown date never clears a claimer.
    """
    since = now - timedelta(days=window_days)
    return {
        row.get("operation_id") or row.get("shop_ref") or row["id"]
        for row in rows
        if row.get("created_at") is None or row["created_at"] >= since
    }


def within_limit(rows, now, limit, window_days):
    return len(compensation_keys(rows, now, window_days)) < limit


def normalise_email(value):
    """Lower-case, drop a +tag, and ignore dots for Gmail. None when it is not an address."""
    if not isinstance(value, str) or value.count("@") != 1:
        return None
    local, domain = value.strip().casefold().split("@")
    if not local or "." not in domain:
        return None
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}" if local else None


def guest_order_ids(order_id, orders, parcels):
    """Orders that belong to the same person as a guest order, by email or delivery address.

    `orders` are rows with id and contact_email; `parcels` rows with order_id, delivery_address
    and city. Returns None when identity is unknown (no usable email and no usable address):
    then nothing can be said about the person's history. Otherwise a set that includes the order.
    """
    from decisionops.domain.address_check import address_key

    email = next(
        (normalise_email(o.get("contact_email")) for o in orders if o["id"] == order_id), None
    )
    key = next(
        (
            address_key(p.get("delivery_address"), p.get("city"))
            for p in parcels
            if p["order_id"] == order_id
        ),
        None,
    )
    if not email and not key:
        return None
    same = {order_id}
    same |= {o["id"] for o in orders if email and normalise_email(o.get("contact_email")) == email}
    same |= {
        p["order_id"]
        for p in parcels
        if key and address_key(p.get("delivery_address"), p.get("city")) == key
    }
    return same

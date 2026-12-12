"""DecisionOps' order tables are a snapshot of what the shop port says (M17-C).

The shop is the source of truth. DecisionOps keeps a synchronised copy (order lines and currency,
plus the guest contact email) because proposals are bound by hash to the facts they were made
from, and repeat-claimer and brake logic read it. The copy is only ever written from a port read
(`get_order`), never from a model or from staff.

* `refresh_order` reads the order through the port and brings the snapshot up to date.
* `gate` runs just before an execution: it re-reads the order through the port, and if anything
  the proposal depends on differs from the snapshot (or the order is gone), the proposal is stale
  and goes back to staff (`order_changed_at_source`). If the platform cannot be reached, nothing
  executes (`SourceUnavailable`): an action is never taken on an order that could not be checked.
* `refresh_open_cases` does the same for orders with a proposal waiting or approved, from the
  worker, so staff see a stale proposal before they confirm it, not after.

The port contract carries lines (variant, quantity, unit price), currency and contact email. A
platform that does not map a field cannot invalidate on it (docs/architecture.md, adapters).
"""

import logging

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from decisionops.domain.cases import clock
from decisionops.store import schema as db

log = logging.getLogger(__name__)


class SourceUnavailable(ValueError):
    """The shop platform could not be read, so the order cannot be verified."""


def _lines(rows):
    return {r["variant_id"]: (int(r["quantity"]), int(r["unit_price_minor"])) for r in rows}


def _order(connection, order_id):
    return (
        connection.execute(sa.select(db.orders).where(db.orders.c.id == order_id))
        .mappings()
        .one_or_none()
    )


def refresh_order(connection, store, order_id, shop=None):
    """Compare the snapshot with the port and write the port's values into it.

    Returns {"changed": bool, "changes": [...], "checked": bool}. `checked` is False when the order
    has no platform number to look up. Raises `SourceUnavailable` if the port cannot be read.
    """
    from decisionops.platforms import client

    order = _order(connection, order_id)
    if order is None or not order["display_number"]:
        return {"changed": False, "changes": [], "checked": False}
    try:
        source = (shop or client.shop(connection, store)).get_order(order["display_number"])
    except Exception as problem:
        log.warning("shop order read failed", exc_info=True)
        raise SourceUnavailable("The shop platform could not be reached") from problem
    if source is None:
        return {
            "changed": True,
            "changes": [{"field": "order", "before": order["display_number"], "after": None}],
            "checked": True,
        }
    held = _lines(
        connection.execute(
            sa.select(db.order_lines).where(db.order_lines.c.order_id == order_id)
        ).mappings()
    )
    seen = _lines(source["lines"])
    changes = []
    if source["currency"] != order["currency"]:
        changes.append(
            {"field": "currency", "before": order["currency"], "after": source["currency"]}
        )
    for variant in sorted(set(held) | set(seen)):
        if held.get(variant) != seen.get(variant):
            changes.append(
                {
                    "field": f"line:{variant}",
                    "before": held.get(variant),
                    "after": seen.get(variant),
                }
            )
    if not changes:
        _fill_email(connection, order, source)
        return {"changed": False, "changes": [], "checked": True}
    unsynced = []
    if source["currency"] != order["currency"]:
        connection.execute(
            db.orders.update().where(db.orders.c.id == order_id).values(currency=source["currency"])
        )
    for variant, (quantity, price) in seen.items():
        if held.get(variant) == (quantity, price):
            continue
        if variant in held:
            connection.execute(
                db.order_lines.update()
                .where(
                    db.order_lines.c.order_id == order_id, db.order_lines.c.variant_id == variant
                )
                .values(quantity=quantity, unit_price_minor=price)
            )
        else:
            connection.execute(
                db.order_lines.insert().values(
                    order_id=order_id,
                    variant_id=variant,
                    quantity=quantity,
                    unit_price_minor=price,
                )
            )
    for variant in sorted(set(held) - set(seen)):
        try:
            with connection.begin_nested():
                connection.execute(
                    db.order_lines.delete().where(
                        db.order_lines.c.order_id == order_id,
                        db.order_lines.c.variant_id == variant,
                    )
                )
        except IntegrityError:
            unsynced.append(variant)  # referenced by shipments or resolutions: a person reconciles
    _fill_email(connection, order, source)
    return {"changed": True, "changes": changes, "unsynced_removals": unsynced, "checked": True}


def _fill_email(connection, order, source):
    email = (source.get("contact_email") or "").strip()[:254]
    if email and not order["contact_email"]:
        connection.execute(
            db.orders.update()
            .where(db.orders.c.id == order["id"], db.orders.c.contact_email.is_(None))
            .values(contact_email=email)
        )


def gate(connection, case, now=None, shop=None):
    """None when the order still matches the snapshot; otherwise the stale check to record."""
    result = refresh_order(connection, _store(connection, case["order_id"]), case["order_id"], shop)
    if not result["changed"]:
        return None
    return {
        "status": "order_changed_at_source",
        "checked_at": clock(connection, now).isoformat(),
        "changes": result["changes"],
        "unsynced_removals": result.get("unsynced_removals", []),
    }


def _store(connection, order_id):
    return connection.scalar(sa.select(db.orders.c.store_id).where(db.orders.c.id == order_id))


def refresh_open_cases(connection, store, now=None, limit=20):
    """Worker pass: orders with a waiting or approved proposal, so a change is seen early."""
    from decisionops.domain.cases import invalidate

    rows = connection.execute(
        sa.select(db.cases.c.id)
        .join(db.orders, db.orders.c.id == db.cases.c.order_id)
        .where(
            db.orders.c.store_id == store, db.cases.c.status.in_(("awaiting_review", "approved"))
        )
        .order_by(db.cases.c.updated_at)
        .limit(limit)
    ).scalars()
    stale = 0
    for case_id in list(rows):
        case = (
            connection.execute(
                sa.select(db.cases)
                .where(db.cases.c.id == case_id)
                .with_for_update(skip_locked=True)
            )
            .mappings()
            .one_or_none()
        )
        if case is None or case["status"] not in ("awaiting_review", "approved"):
            continue
        try:
            check = gate(connection, dict(case), now)
        except SourceUnavailable:
            break  # an unreachable platform stops this pass; nothing is changed
        if check:
            invalidate(connection, dict(case), check, clock(connection, now))
            stale += 1
    return stale

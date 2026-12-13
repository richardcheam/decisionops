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

The port contract carries what can cause a double or wrong compensation: lines (variant,
quantity, unit price), currency, the order status (a cancelled order), the payment status, the
shipping address, the refunds and replacements already recorded at the shop (including ones made
in its back office, deduplicated by the shop's id), and the guest contact email. A platform that
does not map a field cannot invalidate on it (docs/architecture.md, adapters).
"""

import logging

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError, IntegrityError

from decisionops.domain.cases import clock
from decisionops.store import schema as db

log = logging.getLogger(__name__)


# Checks that guard against a double or wrong compensation. If the shop adapter does not declare
# one in `supports`, DecisionOps cannot make that check for the store, so the approval policy
# never auto-approves there and staff are told which check is unavailable.
SAFETY_CHECKS = {
    "compensations": "refunds and replacements already made at the shop",
    "status": "whether the order is cancelled",
    "payment": "the payment status",
}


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


def _norm(value):
    return " ".join(str(value or "").casefold().split())


def refresh_order(connection, store, order_id, shop=None):
    """Compare the snapshot with the port and write the port's values into it.

    Returns {"changed": bool, "changes": [...], "checked": bool}. `checked` is False when the order
    has no platform number to look up. Raises `SourceUnavailable` if the port cannot be read.
    A field the port does not return is not compared (the adapter has not mapped it).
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
    changes, unsynced = [], []
    _sync_currency_and_lines(connection, order, source, changes, unsynced)
    _sync_status(connection, order, source, changes)
    _sync_payment(connection, order, source, changes)
    _sync_address(connection, order, source, changes)
    _sync_compensations(connection, order, source, changes, unsynced)
    _fill_email(connection, order, source)
    return {
        "changed": bool(changes),
        "changes": changes,
        "unsynced_removals": unsynced,
        "checked": True,
    }


def _sync_currency_and_lines(connection, order, source, changes, unsynced):
    order_id = order["id"]
    held = _lines(
        connection.execute(
            sa.select(db.order_lines).where(db.order_lines.c.order_id == order_id)
        ).mappings()
    )
    seen = _lines(source["lines"])
    if source["currency"] != order["currency"]:
        changes.append(
            {"field": "currency", "before": order["currency"], "after": source["currency"]}
        )
        connection.execute(
            db.orders.update().where(db.orders.c.id == order_id).values(currency=source["currency"])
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
                    order_id=order_id, variant_id=variant, quantity=quantity, unit_price_minor=price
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


def _sync_status(connection, order, source, changes):
    status = source.get("status")
    if status in ("open", "cancelled") and status != order["status"]:
        changes.append({"field": "status", "before": order["status"], "after": status})
        connection.execute(
            db.orders.update().where(db.orders.c.id == order["id"]).values(status=status)
        )


def _sync_payment(connection, order, source, changes):
    payment = source.get("payment")
    if not payment or payment.get("status") not in ("paid", "pending", "failed"):
        return
    held = (
        connection.execute(sa.select(db.payments).where(db.payments.c.order_id == order["id"]))
        .mappings()
        .one_or_none()
    )
    new = (payment["status"], int(payment["amount_minor"]), payment["currency"])
    before = held and (held["status"], held["amount_minor"], held["currency"])
    if before == new:
        return
    changes.append({"field": "payment", "before": before, "after": new})
    values = {"status": new[0], "amount_minor": new[1], "currency": new[2]}
    if held:
        connection.execute(
            db.payments.update().where(db.payments.c.order_id == order["id"]).values(**values)
        )
    else:
        connection.execute(db.payments.insert().values(order_id=order["id"], **values))


def _sync_address(connection, order, source, changes):
    shipping = source.get("shipping_address")
    if not shipping:
        return
    new = (shipping.get("address"), shipping.get("city"))
    old = (order["shipping_address"], order["shipping_city"])
    if old == (None, None):
        # First time the snapshot records an address: nothing could have changed yet.
        connection.execute(
            db.orders.update()
            .where(db.orders.c.id == order["id"])
            .values(shipping_address=new[0], shipping_city=new[1])
        )
        return
    if tuple(map(_norm, old)) == tuple(map(_norm, new)):
        return
    changes.append({"field": "shipping_address", "before": list(old), "after": list(new)})
    connection.execute(
        db.orders.update()
        .where(db.orders.c.id == order["id"])
        .values(shipping_address=new[0], shipping_city=new[1])
    )


def _sync_compensations(connection, order, source, changes, unsynced):
    """Bring refunds and replacements recorded at the shop into `resolutions`, once each.

    Deduplicated by the shop's id: something DecisionOps created carries its operation id, so it
    is already known; a back-office refund carries the shop's own reference and is new.
    """
    from datetime import datetime

    rows = connection.execute(
        sa.select(
            db.resolutions.c.id, db.resolutions.c.operation_id, db.resolutions.c.shop_ref
        ).where(db.resolutions.c.order_id == order["id"])
    ).all()
    known = {value for row in rows for value in row if value}
    lines = {
        r.variant_id
        for r in connection.execute(
            sa.select(db.order_lines.c.variant_id).where(db.order_lines.c.order_id == order["id"])
        )
    }
    for entry in source.get("compensations") or []:
        ref = str(entry.get("id") or "")[:80]
        if not ref or ref in known or entry.get("kind") not in ("refund", "replacement"):
            continue
        created = entry.get("created_at")
        moment = datetime.fromisoformat(created) if created else None
        stored = []
        for line in entry.get("lines") or []:
            variant, quantity = line.get("variant_id"), line.get("quantity")
            if variant in lines and isinstance(quantity, int) and 1 <= quantity <= 1000:
                stored.append((variant, quantity))
            else:
                unsynced.append(f"compensation:{ref}:{variant}")
        try:
            with connection.begin_nested():
                for variant, quantity in stored:
                    connection.execute(
                        db.resolutions.insert().values(
                            id=f"SHOP-{ref}-{variant}"[:120],
                            order_id=order["id"],
                            variant_id=variant,
                            quantity=quantity,
                            kind=entry["kind"],
                            created_at=moment,
                            shop_ref=ref,
                        )
                    )
        except DBAPIError:
            # The database guard refuses a compensation beyond the ordered quantity. The shop did
            # it, so the change is still reported (the proposal is stale) and stays reported
            # until a person reconciles it; nothing is hidden and nothing is created.
            unsynced.append(f"compensation:{ref}")
            changes.append(
                {"field": f"compensation:{ref}", "before": None, "after": {"unrecordable": True}}
            )
            continue
        known.add(ref)
        changes.append(
            {
                "field": f"compensation:{ref}",
                "before": None,
                "after": {"kind": entry["kind"], "lines": [list(x) for x in stored]},
            }
        )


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
    """Worker pass over cases that read or hold the order.

    Cases still being investigated only have their snapshot refreshed, so the evidence reads the
    shop's current facts. A case with a waiting or approved proposal whose order changed at the
    source goes back to staff before anyone confirms it.
    """
    from decisionops.domain.cases import invalidate

    rows = connection.execute(
        sa.select(db.cases.c.id)
        .join(db.orders, db.orders.c.id == db.cases.c.order_id)
        .where(
            db.orders.c.store_id == store,
            db.cases.c.status.in_(("open", "needs_review", "awaiting_review", "approved")),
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
        if case is None:
            continue
        try:
            check = gate(connection, dict(case), now)
        except SourceUnavailable:
            break  # an unreachable platform stops this pass; nothing is changed
        if check and case["status"] in ("awaiting_review", "approved"):
            invalidate(connection, dict(case), check, clock(connection, now))
            stale += 1
    return stale


def unavailable_checks(connection, order_id, shop=None):
    """Safety checks this store's shop adapter does not support (read-only, no snapshot write).

    An adapter that declares nothing supports nothing. If the shop cannot be read, every check is
    unavailable: the policy never acts on an order it could not verify.
    """
    from decisionops.platforms import client

    order = _order(connection, order_id)
    if order is None or not order["display_number"]:
        return []
    try:
        source = (shop or client.shop(connection, order["store_id"])).get_order(
            order["display_number"]
        )
    except Exception:
        log.warning("shop order read failed while checking support", exc_info=True)
        return list(SAFETY_CHECKS)
    if source is None:
        return list(SAFETY_CHECKS)
    declared = set(source.get("supports") or [])
    return [name for name in SAFETY_CHECKS if name not in declared]


def unavailable_notice(checks):
    """One line for staff, or None."""
    if not checks:
        return None
    named = "; ".join(SAFETY_CHECKS[name] for name in checks)
    return (
        f"Not checked for this store: {named}. The shop connection does not report it, "
        "so approval needs a person."
    )

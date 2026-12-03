"""Read-only admission rules for a pinned, synthetic retail simulator."""

from collections import Counter
import json
import re

AUTH = {
    "find_user_id_by_email": ("email",),
    "find_user_id_by_name_zip": ("first_name", "last_name", "zip"),
}
WRITE_STATUS = {
    "cancel_pending_order": "pending",
    "modify_pending_order_address": "pending",
    "modify_pending_order_items": "pending",
    "modify_pending_order_payment": "pending",
    "return_delivered_order_items": "delivered",
    "exchange_delivered_order_items": "delivered",
    "modify_user_address": None,
}
READ = {
    "calculate",
    "get_order_details",
    "get_product_details",
    "get_item_details",
    "get_user_details",
    "list_all_product_types",
    "transfer_to_human_agents",
}
YES = re.compile(
    r"(?:yes(?:[, ]+please)?(?:[, ]+(?:go ahead|proceed|i confirm))?|i confirm|please proceed|"
    r"go ahead|that['’]s correct)[.! ]*",
    re.I,
)


def identity_from_result(content, users):
    if not isinstance(content, str):
        return None
    try:
        candidate = json.loads(content)
    except ValueError:
        candidate = content.strip()
    return candidate if isinstance(candidate, str) and candidate in users else None


def scope(db, name, args, identity, user_text):
    if name in AUTH:
        provided = re.sub(r"\s+", " ", user_text.casefold())
        return identity is None and all(
            isinstance(args.get(field), str)
            and bool(args[field].strip())
            and re.search(
                r"(?<![\w@])" + re.escape(args[field].casefold()) + r"(?![\w@])",
                provided,
            )
            for field in AUTH[name]
        )
    if name in {"calculate", "transfer_to_human_agents"}:
        return True
    if not identity or identity not in db.users or name not in READ | WRITE_STATUS.keys():
        return False
    if name in {"get_user_details", "modify_user_address"}:
        return identity == args.get("user_id")
    if name == "get_order_details" or name in WRITE_STATUS:
        order = db.orders.get(args.get("order_id"))
        if order is None or order.user_id != identity:
            return False
        if name == "get_order_details":
            return True
        if order.status != WRITE_STATUS[name]:
            return False
        if name == "cancel_pending_order":
            return args.get("reason") in {"no longer needed", "ordered by mistake"}
        items = args.get("item_ids")
        if items is not None:
            if (
                not isinstance(items, list)
                or not items
                or not all(isinstance(item, str) for item in items)
            ):
                return False
            if Counter(items) - Counter(item.item_id for item in order.items):
                return False
        payment = args.get("payment_method_id")
        if payment is not None and payment not in db.users[identity].payment_methods:
            return False
    return True


def fingerprint(db, args, identity):
    order = db.orders.get(args.get("order_id"))
    user = db.users.get(identity)
    return json.dumps(
        {
            "order": order.model_dump(mode="json") if order else None,
            "user": user.model_dump(mode="json") if user else None,
        },
        sort_keys=True,
    )

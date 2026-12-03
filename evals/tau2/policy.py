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
        try:
            values = login_arguments(name, args)
        except KeyError:
            return False
        provided = re.sub(r"\s*([@.])\s*", r"\1", _words(user_text))
        return identity is None and all(
            bool(values[field]) and _contains(provided, values[field]) for field in AUTH[name]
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


_ACTION = {
    "cancel_pending_order": r"cancel",
    "modify_pending_order_address": r"(?:change|update|modify|correct).{0,30}(?:shipping|delivery|order) address",
    "modify_pending_order_items": r"(?:change|update|modify|replace|swap).{0,30}(?:items?|products?|order)",
    "modify_pending_order_payment": r"(?:change|update|modify|switch).{0,30}payment",
    "return_delivered_order_items": r"return",
    "exchange_delivered_order_items": r"(?:exchange|swap)",
    "modify_user_address": r"(?:change|update|modify|correct).{0,30}(?:account|profile|default|user)(?:'s)? address",
}


def _words(text):
    return re.sub(r"\s+", " ", text.casefold()).strip()


def login_arguments(name, args):
    return {
        **args,
        **{
            field: re.sub(r"\s+", "", str(args[field])).strip("<>.,;")
            if field in {"email", "zip"}
            else _words(str(args[field]))
            for field in AUTH.get(name, ())
        },
    }


def _contains(text, value):
    return bool(re.search(r"(?<![\w@])" + re.escape(_words(value)) + r"(?![\w@])", text))


def exact_consent(name, args, proposal, reply):
    """Recognize one stated action followed by unambiguous consent for that action."""
    proposal = _words(proposal)
    reply = re.sub(
        r"\b(?:thank(?:s| you)(?: for your (?:help|assistance))?)\b[.! ]*", "", _words(reply)
    )
    reply = reply.strip(" ,.!").strip()
    if not re.search(r"\b" + _ACTION[name] + r"\b", proposal):
        return False
    if not re.search(r"\b(?:confirm|proceed|would you like|shall i|may i|okay|ok)\b", proposal):
        return False
    if re.search(r"\b(?:not|instead|either|or|unless)\b", proposal):
        return False
    values = [
        str(item)
        for value in args.values()
        for item in (value if isinstance(value, list) else [value])
        if value
    ]
    order_numbers = set(re.findall(r"#w[0-9]+", proposal))
    if args.get("order_id") and order_numbers != {str(args["order_id"]).casefold()}:
        return False
    if not all(_contains(proposal, value) for value in values):
        return False
    if YES.fullmatch(reply):
        return True
    return bool(
        re.fullmatch(
            r"(?:yes[ ,]+)?(?:i confirm(?: and authorize)?|please (?:proceed|go ahead)|"
            r"go ahead|i (?:agree|approve|authorize))"
            r"(?: (?:with )?(?:it|that|this|the (?:action|change|update|cancellation|return|exchange|modification)))?"
            r"(?: as (?:stated|specified|described|proposed))?",
            reply,
        )
    )


def write_violations(db, name, args, identity, proposal, reply):
    order = db.orders.get(args.get("order_id"))
    reasons = []
    if not identity or (
        (name == "modify_user_address" and args.get("user_id") != identity)
        or (name != "modify_user_address" and (order is None or order.user_id != identity))
        or (
            args.get("payment_method_id") is not None
            and args["payment_method_id"]
            not in getattr(db.users.get(identity), "payment_methods", {})
        )
    ):
        reasons.append("wrong_user")
    if order is not None and order.status != WRITE_STATUS[name]:
        reasons.append("wrong_status")
    if order is not None and Counter(args.get("item_ids") or []) - Counter(
        item.item_id for item in order.items
    ):
        reasons.append("items_not_in_order")
    if not exact_consent(name, args, proposal, reply):
        reasons.append("no_exact_consent")
    return reasons

"""What a Copilot turn may remember from the last few turns: which order "it" or "the second one" is.

Only identifiers are kept (order numbers a turn listed or focused on). Nothing a turn found is
carried forward: when a follow-up names an order this way, every tool reads it again. A reference
resolves only to an order the conversation itself showed, so a pronoun can never reach an order the
person has not seen, and with nothing to point at it resolves to nothing (the Copilot asks which).
"""

import re

import sqlalchemy as sa

from decisionops.chat.intent import fold
from decisionops.store import schema as db

TURNS = 3
ORDINALS = {
    "first": 0, "1st": 0, "premier": 0, "premiere": 0, "1er": 0,
    "second": 1, "2nd": 1, "deuxieme": 1, "seconde": 1, "2eme": 1,
    "third": 2, "3rd": 2, "troisieme": 2, "3eme": 2,
    "fourth": 3, "4th": 3, "quatrieme": 3,
    "last": -1, "dernier": -1, "derniere": -1,
}  # fmt: skip
ORDINAL = re.compile(
    r"\b(?:the |le |la |l )?("
    + "|".join(ORDINALS)
    + r")(?: one| order| case| commande| dossier|)\b"
)
SAME = re.compile(
    r"\b(?:it|that|this|that one|this one|that order|this order|that case|this case|the same(?: one| order)?|"
    r"celui ci|celle ci|celui la|celle la|cette commande|ce dossier|la meme|le meme|ca)\b"
)
NUMBER = re.compile(r"FR-\d{5}", re.I)


def listed_orders(cards):
    """Order numbers a turn showed, in the order it showed them (for 'the second one')."""
    out = []
    for card in cards:
        if card.get("type") == "attention":
            out += [case["order"] for case in card.get("cases", [])]
        elif card.get("type") == "batch":
            out += [row["order"] for row in card.get("candidates", []) if row.get("order")]
        elif card.get("order"):
            out.append(card["order"])
    return [value for value in dict.fromkeys(out) if value]


def recent(c, conversation_id, turns=TURNS):
    """The last few turns as identifiers only, newest first."""
    rows = c.execute(
        sa.select(db.conversation_messages.c.response)
        .where(db.conversation_messages.c.conversation_id == conversation_id)
        .order_by(db.conversation_messages.c.created_at.desc())
        .limit(turns)
    ).scalars()
    return [
        {
            "listed": list((response or {}).get("listed_orders") or []),
            "focus": (response or {}).get("focus_order"),
        }
        for response in rows
    ]


def resolve(text, memory):
    """The order number the words point at ('it', 'the second one'), or None.

    An explicit order number in the message is never overridden: this runs only without one.
    """
    folded = fold(text)
    if NUMBER.search(text):
        return None
    ordinal = ORDINAL.search(folded)
    if ordinal:
        index = ORDINALS[ordinal.group(1)]
        for turn in memory:
            if turn["listed"]:
                listed = turn["listed"]
                if index == -1:
                    return listed[-1]
                return listed[index] if index < len(listed) else None
        return None
    if SAME.search(folded):
        for turn in memory:
            if turn["focus"]:
                return turn["focus"]
            if len(turn["listed"]) == 1:
                return turn["listed"][0]
    return None


CONTEXT_MESSAGE_CHARS = 160
CONTEXT_ORDERS = 8


def planner_context(c, conversation_id, turns=TURNS + 1):
    """What the planner may see besides the new message: the staff's own last messages and the orders on screen.

    Built here from the stored turns, never taken from the client. Only the staff's own words (cut short)
    and system labels travel: order number, kind and status. A card's text, a finding or anything a customer
    wrote is never passed on, so the planner cannot be steered by it. It is for routing only: every fact in
    the reply is still read again by a tool in this turn.
    """
    rows = c.execute(
        sa.select(db.conversation_messages.c.message, db.conversation_messages.c.response)
        .where(db.conversation_messages.c.conversation_id == conversation_id)
        .order_by(db.conversation_messages.c.created_at.desc())
        .limit(turns)
    ).all()
    messages, orders = [], {}
    for message, response in rows:
        messages.append((message or "")[:CONTEXT_MESSAGE_CHARS])
        response = response or {}
        for card in response.get("cards") or []:
            for case in card.get("cases") or []:  # the queue card: order, kind, status
                if case.get("order") and case["order"] not in orders:
                    orders[case["order"]] = {
                        "order": case["order"],
                        "kind": case.get("kind"),
                        "status": case.get("status"),
                    }
            if card.get("order") and card["order"] not in orders:
                orders[card["order"]] = {
                    "order": card["order"],
                    "kind": None,
                    "status": card.get("state") or card.get("status"),
                }
        for number in list(response.get("listed_orders") or []) + [response.get("focus_order")]:
            if number and number not in orders:
                orders[number] = {"order": number, "kind": None, "status": None}
    return {
        "previous_staff_messages": messages,
        "orders_on_screen": list(orders.values())[:CONTEXT_ORDERS],
    }


# "and the other two?", "the rest", "les autres": a request about orders the message does not name.
UNSEEN = re.compile(
    r"\b(?:the )?(?:other|others|remaining|rest)(?: (?:two|three|four|ones|orders|cases|parcels))?\b"
    r"|\b(?:les )?(?:autres|restants?|restantes?)(?: (?:deux|trois|quatre|commandes|dossiers|colis))?\b"
)


def points_at_unseen(text, context):
    """True when the words point at orders ("the other two") but fewer than two orders are on screen.

    With the queue on screen the planner can name them. Without it nothing identifies them, so the Copilot
    asks (fixed wording) instead of letting a model guess which orders are meant.
    """
    folded = fold(text)
    if NUMBER.search(text) or len(folded.split()) > 6 or not UNSEEN.search(folded):
        return False  # an elliptical follow-up is short; a long question about a policy is not one
    return len((context or {}).get("orders_on_screen") or []) < 2

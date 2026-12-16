"""Hand a request to send or approve back to the person (M19).

The Copilot cannot send, approve or confirm. When the person asks it to ("all replies look good, can you send
them?") right after it showed drafts or proposals, it says so and shows those same cards again: the drafts with a
"Send all" button and one Send each, or the proposals with their Approve buttons (creation stays a separate
confirmation). Which cards come back is decided from the conversation's last turn, not from a pattern in the words.
"""

import sqlalchemy as sa

from decisionops.chat.cards import draft_hash, proposal_card, reply_drafts
from decisionops.chat.customer_updates import send_staff_reply
from decisionops.store import schema as db

MAX_DRAFTS = 10

# Fixed sentences, written by us, in the two languages. Singular and plural are separate sentences.
TEXT = {
    (
        "send",
        False,
        False,
    ): "I can't send it myself. Here is the draft again. Nothing is sent until you press Send.",
    (
        "send",
        False,
        True,
    ): "I can't send them myself. Here are the {n} drafts again. Nothing is sent until you press Send all ({n}) or Send on one of them.",
    (
        "send",
        True,
        False,
    ): "Je ne peux pas l'envoyer moi-même. Voici à nouveau le brouillon. Rien n'est envoyé tant que vous n'appuyez pas sur Envoyer.",
    (
        "send",
        True,
        True,
    ): "Je ne peux pas les envoyer moi-même. Voici à nouveau les {n} brouillons. Rien n'est envoyé tant que vous n'appuyez pas sur Send all ({n}) ou sur Envoyer pour l'un d'eux.",
    (
        "approve",
        False,
        False,
    ): "I can't approve it myself. Here is the proposal again. Press Approve, then confirm the creation as a separate step.",
    (
        "approve",
        False,
        True,
    ): "I can't approve them myself. Here are the {n} proposals again. Press Approve on each one, then confirm each creation as a separate step.",
    (
        "approve",
        True,
        False,
    ): "Je ne peux pas l'approuver moi-même. Voici à nouveau la proposition. Appuyez sur Approuver, puis confirmez la création en une étape séparée.",
    (
        "approve",
        True,
        True,
    ): "Je ne peux pas les approuver moi-même. Voici à nouveau les {n} propositions. Appuyez sur Approuver pour chacune, puis confirmez chaque création en une étape séparée.",
}


def last_cards(c, conversation_id):
    """The cards the conversation's latest turn showed (identifiers and kinds are all that is read from them)."""
    response = c.scalar(
        sa.select(db.conversation_messages.c.response)
        .where(db.conversation_messages.c.conversation_id == conversation_id)
        .order_by(db.conversation_messages.c.created_at.desc())
        .limit(1)
    )
    return list((response or {}).get("cards") or [])


def _case_ids(cards, wanted):
    ids = [
        card["case_id"]
        for card in cards
        if card.get("case_id")
        and (
            (
                wanted == "send"
                and card.get("type") == "draft"
                and card.get("kind") == "customer_reply"
            )
            # A turn that started an investigation shows its progress card; the proposal appears on it later.
            or (
                wanted == "approve"
                and card.get("type") in ("proposal", "investigation", "evidence")
            )
        )
    ]
    return list(dict.fromkeys(ids))[:MAX_DRAFTS]


def rebuild(c, store, role, cards, wanted):
    """The same cards as the last turn, read again now (a changed case shows its current state)."""
    case_ids = _case_ids(cards, wanted)
    if wanted == "send":
        shown = reply_drafts(c, store, case_ids)
        if len(shown) >= 2:
            shown.append(
                {
                    "type": "send_all",
                    "count": len(shown),
                    "items": [
                        {
                            "case_id": card["case_id"],
                            "order": card["order"],
                            "content_hash": card["content_hash"],
                        }
                        for card in shown
                    ],
                }
            )
        return shown
    shown = [proposal_card(c, case_id, role) for case_id in case_ids]
    return [card for card in shown if card and not card["created"]]


def wording(wanted, french, cards):
    n = len([card for card in cards if card.get("type") in ("draft", "proposal")])
    return TEXT[(wanted, french, n != 1)].format(n=n)


def send_checked(connection, store_id, actor, items):
    """Send each draft only if it still says what the person saw. One result per draft; none sends twice.

    Each send is the existing `send_staff_reply`, with a request identity made from the draft's hash, so
    pressing Send all and then Send on one draft is the same send, once.
    """
    results = []
    for item in items[:MAX_DRAFTS]:
        case_id, expected = item["case_id"], item["content_hash"]
        try:
            current = {
                card["case_id"]: card for card in reply_drafts(connection, store_id, [case_id])
            }.get(case_id)
        except sa.exc.NoResultFound:  # a case that is not there is a draft that changed
            current = None
        if current is None or current["content_hash"] != expected or not current["can_send"]:
            results.append({"case_id": case_id, "status": "changed"})
            continue
        try:
            with connection.begin_nested():
                send_staff_reply(
                    connection,
                    store_id,
                    case_id,
                    current["text"],
                    request_id=request_identity(expected),
                    actor=actor,
                    conflict_question=current["conflict_question"],
                )
        except (ValueError, LookupError):
            results.append({"case_id": case_id, "status": "failed"})
            continue
        results.append({"case_id": case_id, "status": "sent"})
    return results


def request_identity(content_hash):
    return "draft-" + content_hash[:48]


__all__ = ["draft_hash", "last_cards", "rebuild", "send_checked", "wording"]

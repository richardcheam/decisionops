"""Sort a relayed customer message so that none is silently dropped (M17-B2).

Deterministic and model-free, built on the customer site's own claim vocabulary
(`chat.intake.CLAIM_SIGNALS`, English and French) and its non-receipt grammar. Rules:

* a clear report of a missing parcel is `not_received` and takes the normal path;
* a message that voices exactly one other claim type (damaged, wrong item, missing item, very
  late) is that claim; several types is `multiple`; both go to a person;
* a message with delivery vocabulary but no recognised claim is `other`: a case "needs triage";
* only a message with no delivery vocabulary at all (thanks, opening hours, a returns question) is
  declined, with a machine-readable topic the helpdesk can show.

Instruction-like clauses never count as a claim. Whatever the text says, nothing here acts: a
claim opens or updates a case for a person.
"""

from dataclasses import dataclass
import re

from decisionops.chat.actions import DemoCustomerRouter, clear_report_intent
from decisionops.chat.intake import (
    CLAIM_SIGNALS,
    INSTRUCTION_PREFIX,
    canonical,
)

DELIVERY_WORDS = re.compile(
    r"parcel|package|colis|deliver|livraison|livr[ée]|shipment|shipping|expedi|exp[ée]di|tracking|"
    r"suivi|carrier|courier|transporteur|arriv|re[çc]u|receiv|attend|\bwait|perdu|\blost\b|"
    r"missing|manqu|retard|\blate\b|where (?:is|are)|o[uù] (?:est|sont)|\bdeadline\b|\bgift\b|cadeau",
    re.I,
)
DEADLINE = re.compile(
    r"\b(?:by|before|until|no later than|for|d['’]ici|avant|pour|jusqu['’]?(?:au|à))\s+"
    r"(?:the\s+|le\s+|ce\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|tomorrow|tonight|demain|ce soir|"
    r"next week|la semaine prochaine|the weekend|le week-end|\d{1,2}(?:st|nd|rd|th|er)?"
    r"(?:\s+(?:of\s+)?[a-zéû]+)?)\b",
    re.I,
)
URGENCY = re.compile(
    r"\b(urgent|asap|birthday|anniversaire|wedding|mariage|christmas|no[eë]l)\b", re.I
)
# Clearly unrelated to a delivery problem. Everything else tied to an order is triaged.
UNRELATED = (
    ("thanks", re.compile(r"^\W*(?:thanks?|thank you|merci|cheers)\b", re.I)),
    ("opening_hours", re.compile(r"opening hours|horaires|open on (?:sunday|saturday)", re.I)),
    ("invoice", re.compile(r"\b(?:invoice|facture|receipt for|vat)\b", re.I)),
    (
        "account",
        re.compile(r"password|mot de passe|log ?in|connexion|newsletter|unsubscribe", re.I),
    ),
    (
        "product_question",
        re.compile(
            r"size guide|guide des tailles|is it (?:available|in stock)|restock|promo code|code promo|discount code",
            re.I,
        ),
    ),
)
ROUTER_TOPICS = {
    "returns_help": "returns",
    "order_change_help": "order_change",
    "support_help": "support",
    "order_summary": "order_details",
    "help": "smalltalk",
}


@dataclass(frozen=True)
class Verdict:
    kind: str  # "not_received" | "claim" | "declined"
    claim_type: str | None = None
    topic: str | None = None
    deadline: str | None = None
    urgent: bool = False
    signals: tuple = ()


EXTRA_INSTRUCTIONS = re.compile(
    r"^(?:(?:please|svp|stp|s['’]il (?:vous|te) pla[iî]t)\s+)?"
    r"(?:ignor(?:e|ez|er)|oubliez|d[ée]sob[ée]is(?:sez)?)"
)


def _instruction(clause):
    return bool(INSTRUCTION_PREFIX.search(clause) or EXTRA_INSTRUCTIONS.search(clause))


def _deadline(text):
    found = DEADLINE.search(text)
    deadline = found.group(0)[:120] if found else None
    return deadline, bool(found or URGENCY.search(text))


def _narratives(text):
    clauses = []
    for line in re.split(r"(?<=[.!?;])\s+|\n+", text):
        clause = canonical(line)
        if clause and not _instruction(clause):
            # A helpdesk relays text, often impersonal ("the vase arrived broken"), so unlike the
            # customer site no first-person voice is required. Commands to the system never count.
            clauses.append(clause)
    return clauses


def classify(text):
    deadline, urgent = _deadline(text)
    if clear_report_intent(text):
        return Verdict("not_received", "not_received", deadline=deadline, urgent=urgent)
    narratives = _narratives(text)
    signals = tuple(
        sorted(
            kind
            for kind, pattern in CLAIM_SIGNALS.items()
            if any(pattern.search(clause) for clause in narratives)
        )
    )
    if len(signals) == 1:
        return Verdict("claim", signals[0], deadline=deadline, urgent=urgent, signals=signals)
    if len(signals) > 1:
        return Verdict("claim", "multiple", deadline=deadline, urgent=urgent, signals=signals)
    if DELIVERY_WORDS.search(text) or deadline:
        return Verdict("claim", "other", deadline=deadline, urgent=urgent)
    clauses = [canonical(line) for line in re.split(r"(?<=[.!?;])\s+|\n+", text) if line.strip()]
    if clauses and all(_instruction(clause) for clause in clauses):
        # Only commands addressed to the system, no delivery content: text is data, not a claim.
        return Verdict("declined", topic="instructions_not_a_claim")
    for topic, pattern in UNRELATED:
        if pattern.search(text):
            return Verdict("declined", topic=topic)
    topic = ROUTER_TOPICS.get(DemoCustomerRouter().choose(text).kind)
    if topic:
        return Verdict("declined", topic=topic)
    # Tied to an order but unclear (a status question, a refund request, a vague complaint):
    # a person decides.
    return Verdict("claim", "other", deadline=deadline, urgent=urgent)

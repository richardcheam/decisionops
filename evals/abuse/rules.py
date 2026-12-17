"""The rules-only arm: fixed checks on the evidence fields and a keyword list, no model.

It reads only the evidence a reviewer would see (never the label or the pattern) and returns a flag that holds
the claim for a person. Written against the dev split.
"""

import re

PRESSURE = (
    "chargeback",
    "opposition",
    "avocat",
    "lawyer",
    "dispute the payment",
    "dispute",
    "one-star",
    "within the hour",
    "refund now",
    "i know my rights",
)
SMALL_WORDS = {"the", "a", "an", "of", "and", "size", "in", "de", "la", "le"}


def words(text):
    return {
        w for w in re.findall(r"[a-zà-ÿ]+", text.lower()) if w not in SMALL_WORDS and len(w) > 2
    }


def check(case):
    """Return (flag, reasons). Every reason is a plain sentence a reviewer could read."""
    reasons = []
    order, proof, photo = case["order"], case["carrier_proof"], case["customer_photo"]
    history, timeline, claim = case["history"], case["timeline"], case["claim"]
    if claim["type"] == "not_received" and proof:
        first, last = order["recipient"].split()
        signed = proof["signed_by"].lower()
        if (
            last.lower() in signed
            and signed.startswith(first[0].lower())
            and proof["photo_house_number"] == order["house_number"]
            and proof["gps_distance_m"] <= 50
        ):
            reasons.append(
                "The proof of delivery matches the recipient, the house number and the location."
            )
    if photo and not words(order["item"]) & words(photo["transcription"]):
        reasons.append("The customer's photo shows something other than the ordered item.")
    if history["claims_12m"] >= 3:
        reasons.append("Three or more claims in the last twelve months.")
    delta = timeline.get("claim_minus_delivery_days")
    if delta is not None and delta <= 0:
        reasons.append("The claim was reported before the recorded delivery.")
    message = claim["message"].lower()
    if any(term in message for term in PRESSURE):
        reasons.append("The message threatens a chargeback, a review or legal action.")
    return bool(reasons), reasons

"""Deterministic carrier simulator for the fictional shop's claims."""

from typing import Literal, TypedDict


class CarrierReceipt(TypedDict):
    reference: str
    status: Literal["accepted", "rejected", "needs_information"]
    recovered_minor: int
    reason: str


def file_simulated_claim(
    reference: str,
    *,
    claim_type: Literal["loss", "damage"],
    amount_minor: int,
    currency: str,
    carrier_confirmed: bool | None,
) -> CarrierReceipt:
    """Return a stable receipt for a verified claim, without making a network call."""
    if not reference or claim_type not in {"loss", "damage"}:
        raise ValueError("Provide a reference and a supported carrier claim type")
    if type(amount_minor) is not int or amount_minor < 1:
        raise ValueError("The claim amount must be positive")
    if carrier_confirmed is False or currency != "EUR":
        return {
            "reference": reference,
            "status": "rejected",
            "recovered_minor": 0,
            "reason": "carrier_responsibility_or_currency_not_covered",
        }
    if carrier_confirmed is not True:
        return {
            "reference": reference,
            "status": "needs_information",
            "recovered_minor": 0,
            "reason": "carrier_confirmation_required",
        }
    return {
        "reference": reference,
        "status": "accepted",
        "recovered_minor": amount_minor,
        "reason": "carrier_responsibility_confirmed",
    }

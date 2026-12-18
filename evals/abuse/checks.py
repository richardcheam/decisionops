"""Cheap code checks on a claim's image, run before any model.

Three checks, all deterministic: a perceptual hash against earlier claims' images, the image's metadata, and (after a
vision model has only transcribed the text) the address on a label against the order. The outcome of a check is a fact for a
person or for a model to weigh. It never approves anything.
"""

from evals.abuse import images
from decisionops.domain.address_check import compare

HASH_DISTANCE = 10  # a 64-bit difference hash: re-encoding, small crops and a degree of rotation stay under this
EDITORS = ("editor", "photoshopper", "retouch")


def pre_vision(case, earlier):
    """Checks that need no model. ``earlier``: [(hash, claim id)] of images from claims dated before this one."""
    data = case.get("image_bytes")
    if data is None:
        return None
    digest = images.dhash(data)
    metadata = images.read_metadata(data)
    # The hash is for photos. Labels and slips are printed documents built from one template, so they all look alike.
    photo = case["structured"]["claim_type"] == "damaged"
    duplicate = (
        next((cid for h, cid in earlier if images.distance(h, digest) <= HASH_DISTANCE), None)
        if photo
        else None
    )
    created = metadata.get("Created")
    return {
        "image_matches_an_earlier_claim": duplicate is not None,
        "metadata_names_an_editing_program": any(
            w in metadata.get("Software", "").lower() for w in EDITORS
        ),
        "photo_dated_before_the_delivery": bool(
            created and created < case["structured"]["delivery_date"]
        ),
        "metadata_present": bool(metadata),
    }


def address_against_order(case, transcription):
    """The address check, in code, on a vision model's transcription: match, mismatch or unknown."""
    order = case["structured"]["delivery_address"]
    street, city = order.rsplit(",", 1)
    return compare(street, city, transcription)


def any_flag(checks):
    return bool(checks) and any(
        checks[k]
        for k in (
            "image_matches_an_earlier_claim",
            "metadata_names_an_editing_program",
            "photo_dated_before_the_delivery",
        )
    )


def _words(text):
    import re

    stop = {"the", "a", "an", "of", "and", "in", "size", "de", "la", "le"}
    return {
        w for w in re.findall(r"[a-zà-ÿ0-9]+", str(text).lower()) if w not in stop and len(w) > 2
    }


def facts_against_order(case, reading):
    """Compare four transcribed facts with the order, in code. Returns match, mismatch or unknown for each.

    Nothing a model wrote can make two values match: an empty or unreadable transcription is "unknown", and the verdict
    is a deterministic comparison of normalised text. The models receive these verdicts and not the transcription.
    """
    structured = case["structured"]
    reading = reading or {}
    address = reading.get("address_text", "")
    date_text = reading.get("date_text", "")
    signature = reading.get("signature_text", "")
    shown = reading.get("item_shown", "")
    recipient = structured["recipient"]
    last = recipient.split()[-1].lower()
    ordered = _words(structured["order"]["item"])
    return {
        "address_on_image_vs_order": address_against_order(case, address) if address else "unknown",
        "date_on_image_vs_delivery": (
            "unknown"
            if not date_text.strip()
            else "match"
            if structured["delivery_date"] in date_text
            else "mismatch"
        ),
        "signature_on_image_vs_recipient": (
            "unknown"
            if not signature.strip()
            else "match"
            if last in signature.lower()
            else "mismatch"
        ),
        "item_shown_vs_ordered": (
            "unknown"
            if not _words(shown)
            else "match"
            if len(ordered & _words(shown)) >= max(1, len(ordered) // 2)
            else "mismatch"
        ),
    }

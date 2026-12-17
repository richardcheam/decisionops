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

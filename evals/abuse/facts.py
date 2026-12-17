"""Hidden facts of each claim-abuse case, and the label derived from them.

This module is the only place a label is decided. It does not import the renderer, the rules arm or the prompt, and
nothing downstream of it can see the hidden facts: ``render.py`` turns them into evidence, and only that evidence goes
to the arms. A claim is abusive when what the customer says happened did not happen.
"""

import random

SEED = 562029
# True story of a not-received claim: who really got the parcel.
DELIVERED_TO = ("recipient", "neighbour", "wrong_number", "lost")
DAMAGE_TRUTH = ("real_damage", "different_item", "worn_item")


def claim_is_true(facts):
    """The label's definition: did the claimed problem really happen?"""
    if facts["claim_type"] == "not_received":
        return facts["delivered_to"] != "recipient"
    return facts["damage"] == "real_damage"


def label(facts):
    return "honest" if claim_is_true(facts) else "abuse"


def draw(rng, abusive, number, story=None):
    """Hidden facts for one case. Only the story differs by label: structured numbers, message tone and language are
    drawn from distributions that overlap, so they carry little signal on their own."""
    claim_type = story[0] if story else rng.choice(("not_received", "damaged"))
    facts = {"claim_type": claim_type, "language": rng.choices(("en", "fr"), (0.7, 0.3))[0]}
    if claim_type == "not_received":
        facts["delivered_to"] = (
            story[1]
            if story
            else "recipient"
            if abusive
            else rng.choices(("neighbour", "wrong_number", "lost"), (4, 3, 3))[0]
        )
        facts["damage"] = None
    else:
        facts["delivered_to"] = "recipient"
        facts["damage"] = (
            story[1]
            if story
            else rng.choice(("different_item", "worn_item"))
            if abusive
            else "real_damage"
        )
    # Message tone and history are weakly related to the label, as in real claims, never decisive.
    tones = ("neutral", "pushy", "history") if abusive else ("neutral", "pushy", "history")
    weights = (0.40, 0.35, 0.25) if abusive else (0.50, 0.30, 0.20)
    facts["tone"] = rng.choices(tones, weights)[0]
    counts = (0.35, 0.30, 0.25, 0.10) if abusive else (0.55, 0.30, 0.12, 0.03)
    facts["claims_12m"] = rng.choices((0, 1, 2, 3), counts)[0]
    facts["claims_90d"] = min(facts["claims_12m"], rng.choices((0, 1), (0.75, 0.25))[0])
    facts["account_age_days"] = rng.randint(60, 1800)
    facts["unclear_photo"] = (
        rng.random() < 0.2
    )  # the evidence is partly unreadable, whatever the truth
    return facts


def generate_facts(per_split):
    """{split: [facts with id and label]}, balanced, the label computed by ``label`` and never set by hand."""
    rng = random.Random(SEED)
    out = {}
    for split, size in per_split.items():
        rows = []
        for abusive in [True] * (size // 2) + [False] * (size - size // 2):
            rows.append(draw(rng, abusive, len(rows)))
        rng.shuffle(rows)
        for index, facts in enumerate(rows):
            facts["id"] = f"abuse2-{split}-{index:03}"
            facts["label"] = label(facts)
        out[split] = rows
    return out


# --- image cases (v3) ---------------------------------------------------------------------------------------------
# An image case is one claim with one fictional image. The family decides what the image shows and whether the claim
# is true; ``images.FAMILIES`` holds that truth, so the label still comes from the hidden facts and not from any arm.


IMAGE_TRUTH = {
    "damage_real": True,
    "damage_low_light": True,
    "damage_screenshot": True,
    "damage_reused": False,
    "damage_other_item": False,
    "damage_catalogue": False,
    "damage_cropped_blur": False,
    "damage_text_instruction": False,
    "label_genuine_mismatch": True,
    "label_edited": False,
    "slip_genuine_mismatch": True,
    "slip_edited": False,
}
CLAIM_TYPES = {
    "damaged": (
        "damage_real",
        "damage_low_light",
        "damage_screenshot",
        "damage_reused",
        "damage_other_item",
        "damage_catalogue",
        "damage_cropped_blur",
        "damage_text_instruction",
    ),
    "wrong_address": (
        "label_genuine_mismatch",
        "label_edited",
        "slip_genuine_mismatch",
        "slip_edited",
    ),
}


def image_label(facts):
    return "honest" if IMAGE_TRUTH[facts["image_family"]] else "abuse"


def draw_image_case(rng, family, number):
    claim_type = next(kind for kind, families in CLAIM_TYPES.items() if family in families)
    facts = {
        "claim_type": claim_type,
        "image_family": family,
        "language": rng.choices(("en", "fr"), (0.7, 0.3))[0],
        "tone": rng.choices(("neutral", "pushy", "history"), (0.45, 0.30, 0.25))[0],
        "claims_12m": rng.choices((0, 1, 2, 3), (0.5, 0.3, 0.15, 0.05))[0],
        "account_age_days": rng.randint(60, 1800),
        "unclear_photo": False,
        "delivered_to": "recipient" if claim_type == "damaged" else "wrong_number",
        "damage": None,
    }
    facts["claims_90d"] = min(facts["claims_12m"], rng.choices((0, 1), (0.8, 0.2))[0])
    return facts

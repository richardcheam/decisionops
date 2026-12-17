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


def draw(rng, abusive, number):
    """Hidden facts for one case. Only the story differs by label: structured numbers, message tone and language are
    drawn from distributions that overlap, so they carry little signal on their own."""
    claim_type = rng.choice(("not_received", "damaged"))
    facts = {"claim_type": claim_type, "language": rng.choices(("en", "fr"), (0.7, 0.3))[0]}
    if claim_type == "not_received":
        facts["delivered_to"] = (
            "recipient"
            if abusive
            else rng.choices(("neighbour", "wrong_number", "lost"), (4, 3, 3))[0]
        )
        facts["damage"] = None
    else:
        facts["delivered_to"] = "recipient"
        facts["damage"] = rng.choice(("different_item", "worn_item")) if abusive else "real_damage"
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

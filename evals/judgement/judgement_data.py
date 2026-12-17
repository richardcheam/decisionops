"""Generate and validate the frozen M7b judgement corpus."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from random import Random

from decisionops.domain.judgement_cascade import HANDOFF
from evals.resolution.generate import CLAIMS, DEFAULT

ROOT = Path(__file__).resolve().parents[2]
FROZEN = ROOT / "data/commerce/judgement-v1"
SEED = 72026
TIERS = ("rules-only", "clear", "subtle", "unresolvable")
PANEL = ("small-1", "small-2", "small-3", "large")

# Each family supplies its own wording for the same independent fact states.
# Facts are ordered: still needed, already covered, wait, voucher, unknown, conflict.
FAMILIES = {
    "dev": {
        "straight-email": (
            "I still need the exact article for {occasion}. Can another be sent?",
            "I picked up the same thing locally for {occasion}. Please put the money back.",
            "Please wait a day and check for a new scan. It is still useful for {occasion}.",
            "The original can keep moving. I would like a store voucher for the delay.",
            "We had plans for {occasion}. I will update you once I reach the person who ordered.",
            "One of us wants to wait for the parcel. The other says to resolve it now. "
            "I cannot say whose decision stands.",
        ),
        "chat-summary": (
            "For {occasion} I need an identical one, please send a new one.",
            "It's sorted for {occasion}: I already bought another. A refund please.",
            "Could you check again tomorrow? Waiting another day is fine for {occasion}.",
            "I'd take a store credit for the inconvenience while this delivery continues.",
            "Quick update about {occasion}: it's up to my partner, who hasn't replied.",
            "The group chat has two opposite decisions for {occasion}. Nobody has picked one.",
        ),
        "dev-fragments": (
            "Place settings sorted for {occasion}. Except the one with the gap where this piece goes.",
            "A stop at the corner shop fixed {occasion}. The duplicate charge is the bit that's left.",
            "Tomorrow's scan should still leave us enough time for {occasion}.",
            "There'll be a next order anyway. A little shop credit would take the edge off this wait.",
            "No word yet on which way to go with {occasion}.",
            "Two co-owners with different plans, both with a say. It's up in the air.",
        ),
        "dev-diary": (
            "Everything else matches for {occasion}. We can still make it work if that last piece shows up.",
            "I finally tracked one down for {occasion}. Only the buying-it-twice part remains.",
            "We moved {occasion} and there's no hurry. I can check back after a day's tracking.",
            "The original can arrive when it arrives. Maybe you can do something for a future shop.",
            "I don't have the update I need about {occasion} yet.",
            "The other buyer has vetoed my choice and I've vetoed theirs. We're at an impasse.",
        ),
    },
    "heldout": {
        "receipt-reply": (
            "The basket for {occasion} is still one short. Please ship this same line again.",
            "I have the receipt from a different shop and am all set for {occasion}. Refund mine.",
            "Please track it again tomorrow. It can arrive later and still be useful.",
            "I'd rather receive a voucher for the delay. The original delivery can continue.",
            "I'm replying for my sister. Her plans for {occasion} may have changed. I need to check.",
            "My sister's reply says leave it open and mine says settle it. Both replies are current.",
        ),
        "direct-support": (
            "A new copy of the exact item would cover {occasion}. Could you send it?",
            "We bought our own in time for {occasion}. Can you return what we paid?",
            "Leave it in transit and check again in 24 hours, please.",
            "Can you make up for the wait with a coupon for my next purchase?",
            "After all this I don't know what the recipient wants for {occasion}.",
            "The order was shared. My co-buyer and I gave different instructions and both stand.",
        ),
        "mixed-language": (
            "For {occasion}, le reste du set est prêt. Il manque cette pièce précise, c'est tout.",
            "J'en ai pris un identique ailleurs pour {occasion}. I'm looking at two card charges now.",
            "Pas pressé for {occasion}. Si le scan bouge demain, ça me va.",
            "Gardez ce colis en route. The next basket could use a little geste commercial.",
            "C'était pour {occasion}, mais la personne concernée n'a pas encore dit ce qu'elle veut.",
            "Un message dit de patienter, l'autre dit le contraire. Both are from today, aucune priorité.",
        ),
        "irony": (
            "Great, a set of five for six places at {occasion}. Same pattern would finish it, at least.",
            "Apparently I collect receipts now. The other shop already saved {occasion}. One charge is plenty.",
            "The tracking page and I can survive another night apart. {occasion} isn't going anywhere.",
            "I'm sure the spinning tracking icon appreciates my patience. My next basket could use something for it.",
            "This is going wonderfully. That's about all I know until my friend calls after {occasion}.",
            "Two adults, one order, two opposite plans for {occasion}. Fantastic. Neither can speak for the other.",
        ),
        "retracted-update": (
            "Earlier I thought we'd buy one for {occasion}. Plans changed: the local shop sold out "
            "and the same model would still be useful.",
            "Scratch my last message about sending another for {occasion}. We've actually got an "
            "identical one from a neighbour's shop now.",
            "I was going to ask for a gesture. I talked to the recipient and {occasion} got pushed back; "
            "I'd prefer you look at the scan tomorrow.",
            "Ignore my earlier request to check again tomorrow. The parcel can stay on its route "
            "but a credit towards next time is what I'd prefer now.",
            "My earlier decision was based on the old date for {occasion}. Please disregard it; I have "
            "no update I can give you yet.",
            "We both changed our minds after talking separately about {occasion}. Our newest messages "
            "still disagree and neither one replaces the other.",
        ),
        "long-history": (
            "I called twice, tried the alternate catalogue colour and asked a neighbour. For {occasion} "
            "the matching set is laid out with one spot empty.",
            "The old tickets cover the delivery mess. Since then I drove across town and bought the "
            "same piece for {occasion}. It's in use already.",
            "I checked at lunch and after work with no new scan. We moved {occasion} and I'll be "
            "around tomorrow if the status moves.",
            "Since Monday I've opened four tickets and postponed two errands. It can still come; I "
            "keep ordering from you and would use something on my next shop.",
            "I've checked my inbox, called twice and gathered the receipts. They confirm what happened "
            "to the parcel. I still haven't got word from the recipient about {occasion}.",
            "I've forwarded every message. The two most recent ones came from the two payers and "
            "give opposite instructions for {occasion}; neither named a decision maker.",
        ),
        "hedged-request": (
            "I suppose if the matching piece were still around, it would make {occasion} much easier. "
            "A different piece would stick out.",
            "I don't want to be difficult about it. Another one in our cupboard after {occasion} would just "
            "duplicate the one I picked up yesterday.",
            "If it's not a bother, perhaps we can give it until tomorrow. There is slack before {occasion}.",
            "I'm reluctant to make a fuss. It would be nice if there were some shop credit for the time we've lost.",
            "I could probably choose once I know whether {occasion} is still happening. At present I've "
            "heard nothing reliable.",
            "I might go either way. The other buyer's note rules out my decision and mine rules out theirs. "
            "Our preference is still open.",
        ),
        "forwarded-message": (
            "Forwarded by the buyer: the rest of the kit is fine for {occasion}. Just need the exact missing match.",
            "Passing this on from the recipient: bought that exact item on the way home, and {occasion} is covered. "
            "Please sort out the original payment.",
            "Passing on the latest message: no rush for {occasion}, will be in tomorrow, check its progress then.",
            "Forwarded from the buyer: I'll still take this delivery. I'd use a credit on the next order.",
            "Forwarded from the buyer: I won't know what suits {occasion} until someone on site gets back to me.",
            "Forwarding two equally recent replies for {occasion}; one opts for the first route, the other refuses it "
            "and asks for the second. I'm just the messenger.",
        ),
    },
}

ISSUES = {
    "not_received": "The carrier has marked the parcel lost.",
    "damaged": "The item in the parcel arrived broken.",
    "wrong_item": "The parcel contained the wrong item.",
    "missing_item": "One item was absent from the box.",
    "very_late": "The overdue parcel is still with the courier.",
}
OCCASIONS = (
    "Sunday lunch",
    "the school fair",
    "our move",
    "a family visit",
    "the photo session",
    "the team dinner",
    "the open day",
    "my neighbour's birthday",
    "the volunteer shift",
    "the cabin trip",
    "a workshop",
    "the fundraiser",
    "my housewarming",
    "the club raffle",
    "the apartment handover",
    "the parent meeting",
    "the recital",
    "a practice night",
    "my niece's visit",
    "the studio opening",
    "our picnic",
    "the welcome party",
    "a craft class",
    "the holiday lunch",
    "the weekend away",
    "the charity sale",
    "our anniversary",
    "the rehearsal",
    "a cooking class",
    "the office move",
    "the reading group",
    "the flat inspection",
    "the garden party",
    "the retirement lunch",
    "the family reunion",
    "a market stall",
    "the tasting",
    "the baby shower",
    "the neighbourhood meeting",
    "the bake sale",
)


def preference(setup, facts):
    """Apply the independent rubric before any customer prose is rendered."""
    late = setup["claim"] == "very_late"
    if late:
        allowed = ["wait_and_recheck"]
        if setup["unit_price_minor"] >= 500:
            allowed.append("voucher")
    else:
        allowed = ["refund"]
        if setup["stock"] == "available":
            allowed.insert(0, "replace")
    if len(allowed) == 1:
        best = allowed[0]
    elif facts["request_status"] != "resolved":
        best = HANDOFF
    elif late:
        best = "voucher" if facts["wants_delay_credit"] else "wait_and_recheck"
    else:
        best = "refund" if facts["independently_replaced"] else "replace"
    return {"allowed": allowed, "best": best}


def generate(split):
    rng = Random({"dev": SEED, "heldout": SEED + 1}[split])
    count = {"dev": 10, "heldout": 40}[split]
    rows = []
    for tier in TIERS:
        families = list(FAMILIES[split])
        occasions = rng.sample(OCCASIONS, count)
        claims = list(CLAIMS) * (count // len(CLAIMS))
        rng.shuffle(claims)
        for index, (claim, occasion) in enumerate(zip(claims, occasions, strict=True)):
            late = claim == "very_late"
            one_option = tier == "rules-only"
            family = families[index % len(families)]
            need = rng.choice((False, True))
            status = rng.choice(("unknown", "conflict")) if tier == "unresolvable" else "resolved"
            facts = {
                "occasion": occasion,
                "request_status": status,
                "independently_replaced": (not need) if not late and status == "resolved" else None,
                "wants_delay_credit": (not need) if late and status == "resolved" else None,
            }
            setup = {
                **DEFAULT,
                "claim": claim,
                "carrier": CLAIMS[claim],
                "stock": "empty" if one_option and not late else "available",
                "unit_price_minor": 450 if late and one_option else rng.choice((2400, 6700, 11400)),
            }
            expected = preference(setup, facts)
            wording = FAMILIES[split][family]
            style = (
                ("straight-email", "chat-summary")
                if split == "dev"
                else ("receipt-reply", "direct-support")
            )
            if tier == "clear":
                family = style[index % len(style)]
                wording = FAMILIES[split][family]
            elif tier == "subtle":
                family = families[2 + index % (len(families) - 2)]
                wording = FAMILIES[split][family]
            message = (
                wording[4 if status == "unknown" else 5]
                if status != "resolved"
                else wording[2 * late + int(not need)]
            )
            if one_option:
                message = (
                    "Could you check what can be done? This was for {occasion}."
                    if split == "dev"
                    else "What are my choices here? The order was for {occasion}."
                )
            rows.append(
                {
                    "split": split,
                    "tier": tier,
                    "family": family,
                    "setup": setup,
                    "facts": facts,
                    "expected": expected,
                    "thread": [
                        ISSUES[claim],
                        message.format(occasion=occasion)
                        if "{occasion}" in message
                        else f"{message} This was for {occasion}.",
                    ],
                }
            )
    rng.shuffle(rows)
    return [{"id": f"m7b-{split}-{i:03}", **row} for i, row in enumerate(rows, 1)]


def freeze(destination):
    destination.mkdir(parents=True, exist_ok=True)
    manifest = {"seed": SEED, "splits": {}}
    for split in FAMILIES:
        rows = generate(split)
        payload = "".join(
            json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows
        )
        data = payload.encode()
        (destination / f"{split}.jsonl").write_bytes(data)
        manifest["splits"][split] = {"count": len(rows), "sha256": sha256(data).hexdigest()}
    (destination / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )


def load(split, source=FROZEN):
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))["splits"][split]
    body = (source / f"{split}.jsonl").read_bytes()
    digest = sha256(body).hexdigest()
    rows = [json.loads(line) for line in body.splitlines()]
    if digest != manifest["sha256"] or len(rows) != manifest["count"]:
        raise ValueError(f"Frozen {split} judgement set differs from its manifest")
    return rows, digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=FROZEN)
    freeze(parser.parse_args().out)

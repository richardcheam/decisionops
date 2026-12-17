# Claim-abuse cascade, redesigned set: hypothesis written before the held-out run

The first design (`claim-abuse-hypothesis.md`) put abuse signals in structured fields, which let a rules arm read them
for free and made it win. It is now development material. This is the one round of redo before the cascade is kept or
dropped.

## What changed

- **Signals only in unstructured inputs.** The carrier's free-text note, the transcribed delivery and damage photos, and the
  customer's message hold the evidence. The structured fields (claim counts, account age, order value, delivery scan) are
  drawn from overlapping distributions for abusive and honest cases and carry little signal alone.
- **Rules arm sees structured fields only** (`evals/abuse/rules_v2.py` receives `case["structured"]`).
- **Labels from hidden facts.** `evals/abuse/facts.py` draws the facts and decides the label (a claim is abusive when what
  the customer says happened did not). It imports neither the renderer, the rules nor the prompt. Labels are written to
  separate files, `*-labels.jsonl`, and arms load only the evidence file.
- **Sets.** 60 dev cases for the prompt and the rules; 120 held-out cases, run once. A third in French; about 5% of messages
  carry an instruction aimed at the reviewer; about 20% have an unclear photo.

## Arms and score

Unchanged: rules only, small model (`default_small` of the aws profile), large model (`large`), and a cascade that asks the
large model when the small one is under 0.8 confidence, fails, or disagrees with the rules arm. Euros per 1,000 cases: value of
abusive claims not flagged, plus EUR 4 per honest customer held, plus model cost. A failed call holds the claim.

## Hypothesis (same as before)

The cascade's total loss is within 10% of the large model's (cascade <= 1.10 x large), **and** its model cost is under 50% of
the large model's model cost.

## Decision

Report either way. If the cascade fails again, it is removed from the README and architecture claims, and the result stays in
`docs/evaluation.md` as a negative finding. The code path is removed only if nothing else uses it. No threshold, prompt or rule
changes after the held-out run.

---

# Amendment, committed before the 1,000-case run

The 120-case held-out run above was seen (the cascade failed both parts: +30% loss against the large model, model cost not
under half). It is now development data. The 1,000-case set is the new held-out set, run once, after this amendment.

## Changes to scoring

1. **Base rate.** The test set stays balanced (half abusive) for statistical power. Every result is also re-weighted to a
   realistic abuse rate: **5% primary**, 2% and 10% as sensitivity. Re-weighting uses each arm's per-class rates (share of abusive
   claims it let through, share of honest customers it held) and its average model cost per claim.
2. **Honest holds are a constraint.** The primary metric is **EUR of abusive claims paid out per 1,000 claims, among arms that wrongly
   hold at most 10% of honest customers.** An arm above 10% is reported but cannot win. EUR totals are also reported with an honest
   hold costed at EUR 4 (staff time) and at EUR 25 (staff time plus customer impact); both are assumptions, stated as such.
3. **Cascade.** Removed from claims. Its two results stay in `docs/evaluation.md` as a negative finding. In the 1,000-case run the
   arms are rules, small model and large model; the cascade row is shown only because it is computed from the same saved calls at
   no extra cost. It cannot win.
4. **AI-generated photos are excluded.** No image generator is available here, and a hand-made imitation would prove nothing, so
   the attack type is left out and the report says so.
5. **Headline to aim for** (filled in only by the script from the saved run): "AI reading notes, photos and messages catches X% of
   the abusive claims the rules miss, at Y% of honest customers held, for EUR Z of model cost per 1,000 claims."

## Image attacks and cheap code checks (before any model)

Generated, fictional images only (Pillow): an edited address on a shipping label, an edited date or signature on a proof-of-delivery
slip, the same damage photo reused across two claims, a photo of a different item, a catalogue-style image, heavy crop or blur,
and text in the image that tries to instruct the model. Honest look-alikes: real damage, bad lighting, phone screenshots. Code
checks run first and are free: a perceptual hash across claims (duplicate photos), metadata and date consistency, and the label
address against the order address. The outcome of every arm is "flag for a person" or "no concern". Never an approval.

## Subset first

A 100-case subset runs first and its projected full cost is logged; the full run is capped at $5.

## Cost projection, logged before the full run

An evenly spaced 100-case subset of the held-out set ran first, only to project cost (27 images, 0 failed calls, 40 throttling
retries on the vision model): $0.119 actual, so about $1.19 for the full 1,000 against the $5 cap. Its answers are not used for
any change: the prompts, thresholds and rules are frozen at the commit that precedes the full run.

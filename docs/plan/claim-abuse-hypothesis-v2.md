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

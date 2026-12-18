# Claim-abuse, confirmatory run: plan committed before the run

The 1,000-claim run (`claim-abuse-hypothesis-v2.md`) found that no model arm held 10% or fewer of honest customers. Its
exploratory split pointed at the image reading: on claims without an image the large model caught 96% of abuse and held
2.9% of honest customers; on claims with an image it held 75.3%, mostly by flagging honest drawn photos from an overall
impression of the picture. This run tests the change that split suggests. It is confirmatory: one change, one run.

## The change

- **A model may flag only from text signals** (the carrier's note, the customer's message, the claim counts) **and from facts
  read off photos that code compares with the order.** The vision model only transcribes four things: the address, the date, the
  signature and the item shown. It writes no judgement about the picture: no "looks edited", no "looks like a catalogue image", no
  "damage visible", no "text hidden".
- **Code does every comparison**, deterministically: the address on a label or slip against the order's delivery address (the
  existing `domain/address_check.py`), the date on a slip against the recorded delivery date, the signature against the
  recipient's name, the item shown against the ordered item. The models receive only the verdicts (`match`, `mismatch`,
  `unknown`), never the transcription and never the image. Text written inside an image therefore cannot reach a model.
- The cheap code checks that already exist are kept as facts: a perceptual hash against earlier claims' damage photos, the
  metadata naming an editing program, a photo dated before its delivery.
- The prompt is written and tuned on the previous run's development split (120 claims, now development data), at most two
  rounds. It is then frozen.

## Held-out set

A fresh set, `data/commerce/claim-abuse-v4/`: about 400 claims (280 text, 120 with a fictional image), a new seed, the same generator,
families and labels from hidden facts as before. Half abusive, stratified by case type and abuse type. AI-generated photos are
excluded for the same reason as before. The set is not seen before the run.

## Arms, scoring, rule

Rules only (structured fields and the code checks), small model, large model. No cascade. Scoring is unchanged: euros of abuse
paid out per 1,000 claims at 5% abusive (2% and 10% as sensitivity), among arms that wrongly hold at most 10% of honest customers;
totals at EUR 4 and EUR 25 per hold; 95% intervals. The cap is $2 and the set runs once.

## What is expected to fail

The edited-label attack. Without a judgement about the picture, an edited label that shows a different address looks, to the
code, like a genuine mismatch. Only the metadata check can tell them apart, and half of the edited images have their metadata
stripped. This is reported as a known limitation, with its euro cost, and not worked around.

## Prediction, recorded before the run

If the earlier finding is right, a model arm will hold at most 10% of honest customers on the image claims too, and the large
model will pay out less abuse than the rules arm. If the model arms still hold more than 10% of honest customers, the finding was
wrong and the report says that the image reading was not the cause.

## Development run and freeze (committed before the held-out run)

One development run on the 120-claim development split with the prompt as first written: no prompt tuning rounds were used.
Large model: 47 of 60 abusive claims caught, 3 of 60 honest customers held (5%). Small model: 55 of 60 caught, 40 of 60 honest
held (67%), so it is expected to stay out of the winning set. The prompts, the four-fact schema, the verdict rules and the
thresholds are frozen at this commit. The held-out set runs once.

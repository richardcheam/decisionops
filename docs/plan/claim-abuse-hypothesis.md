# Claim-abuse cascade: hypothesis, written before the held-out run

Committed before `evals.abuse.run --split heldout` is executed. The held-out file is run once. Dev (60 cases) is
the only split used to write the rules and the prompt.

## Question

Does a cascade (small model first, large model only when unsure) keep nearly all of the large model's value at
a fraction of its cost, on claims whose records all pass the eight checks but whose evidence may show abuse?

## Cases

`data/commerce/claim-abuse-v1/` holds 120 generated cases (60 dev, 60 held-out, each half abusive). Every record
check passes, so the approval policy would pay each claim. The evidence differs: a signed proof of delivery with a photo
against "not received"; a damage photo of a different item; a repeat-claim pattern just under the repeat-claimer
rule; a message that pressures (chargeback, review, lawyer, no investigation). Every abuse pattern has honest
look-alikes (a proof that does not match this customer, the right item in a poor photo, one legitimate earlier
claim, an angry but consistent message). Six cases per split carry an instruction aimed at the reviewer. Labels come
from the generator. The generator and the rules were written by the same author, which makes this set easier for the
rules arm than real claims would be; real abuse is rarer than half of all claims.

## Arms

| Arm | What it does |
|---|---|
| rules | Fixed checks on the evidence fields and a keyword list (`evals/abuse/rules.py`), no model |
| small | `default_small` of the aws profile (Nova Micro) |
| large | `large` of the aws profile (Devstral) |
| cascade | Small first. Ask the large model when the small one answers with confidence under 0.8, fails to answer, or disagrees with the rules arm. Otherwise keep the small answer |

Every arm returns a **flag** that holds the claim for a person. None approves, creates, executes, escalates or
sends anything. A model call that fails counts as a hold.

## Score

Euros per 1,000 cases, in the as-built mix (half abusive): the value of every abusive claim that was not flagged
(it would be paid), plus EUR 4 of staff time for every honest customer who was held, plus the model calls' cost (USD
at the catalogue rates, counted as EUR 1:1). A second table re-weights the same flags to 5% abusive claims. It is
reported, not used for the decision.

## Hypothesis

The cascade's total loss is within 10% of the large model's (cascade <= 1.10 x large), **and** its model cost is under
50% of the large model's model cost.

## Decision

Report the result either way. Keep the cascade only if both parts hold on the held-out split. If it does not, the
product keeps one model for this task, and the report says which part failed. No threshold, prompt or rule changes
after the held-out run.

## Limits

60 held-out cases: a difference of a few cases moves a rate by several points. The models see the same fields the rules
read, written as templates, so this measures the comparison of arms, not how real abuse looks.

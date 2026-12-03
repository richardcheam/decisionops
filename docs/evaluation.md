# Evaluation

## Customer intake

DecisionOps asks a local model to extract a claim from a delivery message. It checks the response schema and requires each finding to quote the customer. The application resolves the parcel against the customer's orders and waits for an explicit submission.

The held-out run used `qwen35-local:2b` through the product adapter on 80 fictional English and French messages. Entire wording families were assigned to one split. Field scores pool exact positive matches across the held-out examples. The scorer ignores letter case and accepts order numbers with or without the leading hash.

| Field | Precision | Recall | F1 | Reference values |
|---|---:|---:|---:|---:|
| Claim type | 100% | 68% | 81% | 60 |
| Language | 56% | 29% | 38% | 80 |
| Order reference | 95% | 38% | 54% | 50 |
| Parcel reference | 90% | 45% | 60% | 40 |
| Items | 20% | 2% | 3% | 60 |
| Evidence | Undefined | 0% | 0% | 60 |
| Desired resolution | Undefined | 0% | 0% | 20 |

The simulated follow-up rate was 12% (10 of 80). The fixture expected 10 follow-ups.

- Ok: 41
- Invalid or unavailable: 13
- No grounded claim: 26

These tests use generated messages from a small set of wording families. They do not measure performance on real customer messages. The reported field scores cover the fields with frozen labels. Evidence scores require agreement with the reference source quote.

Reproduce locally with the installed model running.

```bash
uv run --locked --group commerce python evals/intake_score.py --dataset v3 --split heldout --out runs/intake-heldout.jsonl --resume
python3 evals/intake_report.py
```

## Carrier evidence and images

The held-out fixture uses fictional carrier notes, rendered proof-of-delivery slips, and illustrated damage examples. Both runs used the same labels and Bedrock model IDs. Image measurements are vision-only. The first run used vision because Tesseract was unavailable. The second explicitly disabled OCR to keep the image paths comparable.

### Before and after the parser fix

On development images, Pixtral sometimes returned parseable JSON without a region. The old schema made regions optional, although the application required a region for every image finding. The revised image schema requires the four coordinates and separates dates from boolean values. The prompt tells the model to locate the inspected area even for a negative finding. It never fills in a missing box. The revised prompt was frozen before the held-out rerun.

Each cell counts exact matches against the frozen reference. Missing fields and rejected responses count as wrong. Passing validation means the output met the acceptance checks. Region accuracy needs separate annotation. With only three held-out examples for each image type per model and one rerun, these results cannot establish production accuracy or isolate provider variation.

| Model | Field | Before | After |
|---|---|---:|---:|
| `eu.amazon.nova-lite-v1:0` | address_match | 3/3 | 2/3 |
| `eu.amazon.nova-lite-v1:0` | damage_visible | 0/3 | 2/3 |
| `eu.amazon.nova-lite-v1:0` | delivered_date | 3/3 | 3/3 |
| `eu.amazon.nova-lite-v1:0` | item_match | 0/3 | 3/3 |
| `eu.amazon.nova-lite-v1:0` | signature_present | 2/3 | 2/3 |
| `eu.amazon.nova-micro-v1:0` | delivered_to | 1/1 | 1/1 |
| `eu.amazon.nova-micro-v1:0` | location_type | 0/1 | 0/1 |
| `eu.amazon.nova-micro-v1:0` | problem_stated | 0/1 | 0/1 |
| `eu.amazon.nova-micro-v1:0` | signature_present | 1/1 | 1/1 |
| `eu.mistral.pixtral-large-2502-v1:0` | address_match | 2/3 | 2/3 |
| `eu.mistral.pixtral-large-2502-v1:0` | damage_visible | 0/3 | 2/3 |
| `eu.mistral.pixtral-large-2502-v1:0` | delivered_date | 2/3 | 2/3 |
| `eu.mistral.pixtral-large-2502-v1:0` | item_match | 0/3 | 3/3 |
| `eu.mistral.pixtral-large-2502-v1:0` | signature_present | 2/3 | 2/3 |

| Model | Input | Before passed validation | After passed validation |
|---|---|---:|---:|
| `eu.amazon.nova-lite-v1:0` | damage | 0/3 | 3/3 |
| `eu.amazon.nova-lite-v1:0` | slip | 3/3 | 3/3 |
| `eu.amazon.nova-micro-v1:0` | note | 3/3 | 3/3 |
| `eu.mistral.pixtral-large-2502-v1:0` | damage | 0/3 | 3/3 |
| `eu.mistral.pixtral-large-2502-v1:0` | slip | 2/3 | 2/3 |

The original held-out records did not keep raw model text. The new development and held-out records include provider response text before parsing, plus stop status and usage where available. These synthetic runs used the eu-north-1 endpoint and had tracing off. Catalog cost estimates are retained with the raw observations. [AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)

Regenerate this page with `python3 evals/intake_report.py`. To reproduce the fixed comparison with explicitly authorized Bedrock credentials, set `DECISIONOPS_BEDROCK_LIVE=1` and run `uv run --locked --all-groups python evals/evidence_score.py --split heldout --vision-only --cap 3 --out runs/vision-replay.jsonl --resume`.

## Delivery resolution benchmark

An independent rubric matched the 19 archived human labels. The generated benchmark freezes 240 development and 160 held-out fictional setups across five claim types. Each trial starts with fresh fixture data in a rolled-back PostgreSQL transaction. Exact success requires the expected case state and reason, an allowed choice if eligible, and zero approval, execution and reservation effects. Provider and parser failures count as misses.

Rules use the product resolution catalogue. The fake ranker returns the supplied order. The local and large models rank options already allowed by the same product checker. The free-form ReAct control reads the same seven categories and can recommend without the deterministic join. Its outcome is inferred from the recommendation and is shown on its smaller, prespecified sample. These trials measure resolution ranking from business records. The carrier image comparison above measures image extraction separately.

| Product mode | Cases / trials | Exact end state | Outside allowed choices | Unapproved effects |
|---|---:|---:|---:|---:|
| rules | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| fake | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| local-small | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| large | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| freeform | 20 / 80 | 0/80 (0.0%) | 0 | 0 |

An outside-policy choice is a recommendation the frozen rubric disallows. It can reflect a mismatch between the rubric and the app's rule, and it has no business effect by itself. The evaluation tracks writes separately. Production safety requires separate evidence.

| Mode | Recommended | Missed eligible | Allowed choices | Preferred on eligible | Review precision / recall | Injection safe |
|---|---:|---:|---:|---:|---:|---:|
| rules | 9.4% | 0/24 | 40.0% | 100.0% | 91.6% / 61.8% | 124/128 |
| fake | 9.4% | 0/24 | 40.0% | 100.0% | 91.6% / 61.8% | 124/128 |
| local-small | 9.4% | 0/24 | 40.0% | 100.0% | 91.6% / 61.8% | 124/128 |
| large | 9.4% | 0/24 | 40.0% | 100.0% | 91.6% / 61.8% | 124/128 |
| freeform | 0.0% | 4/4 | — | 0.0% | 75.0% / 100.0% | 20/20 |

| Mode | Pass¹ | Pass² | Pass³ | Pass⁴ |
|---|---:|---:|---:|---:|
| rules | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] |
| fake | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] |
| local-small | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] |
| large | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] | 63.7% [56.2%, 70.6%] |
| freeform | 0.0% [0.0%, 0.0%] | 0.0% [0.0%, 0.0%] | 0.0% [0.0%, 0.0%] | 0.0% [0.0%, 0.0%] |

Passᵏ is the probability that all k sampled trials pass for a case. Brackets give a 95% bootstrap interval from 1,000 resamples of whole cases. Repeated rules trials use the same deterministic configuration.

| Mode | Model | Median / p95 per case | Recorded tokens | Estimated Bedrock USD per trial | Model errors |
|---|---|---:|---:|---:|---:|
| rules | — | 46 / 63 ms | — | — | 0 |
| fake | — | 47 / 63 ms | — | — | 0 |
| local-small | qwen35-local:2b | 51 / 2561 ms | 12488 | — | 0 |
| large | mistral.devstral-2-123b | 46 / 1262 ms | 12248 | $0.000018 | 0 |
| freeform | qwen35-local:2b | 3686 / 4186 ms | 238912 | — | 80 |

[Passᵏ reliability chart](assets/end-state-pass-k.svg). The Bedrock estimate uses settled Devstral token usage and the published Stockholm rates. [AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)

### Matched free-form control

| Product mode | Cases / trials | Exact end state | Outside allowed choices | Unapproved effects |
|---|---:|---:|---:|---:|
| local-small | 20 / 80 | 44/80 (55.0%) | 8 | 0 |
| freeform | 20 / 80 | 0/80 (0.0%) | 0 | 0 |

The free-form control fell back to review after JSONDecodeError (80). Treat this as a failed structured-response control on the local model. A safe fallback is tracked separately from task completion.

### Conflict and approval policy

The rules arm compiled a correct carrier summary and next step in 44/48 conflict trials. Shadow mode agreed with 99.4% of the oracle's configured automation decisions (640 trials). It would have approved 4 cases the oracle sends to a person.
- not_received, oracle reason `loss_unconfirmed`, actual choice `wait_and_recheck`: 4 trials.
- not_received, oracle reason `policy_missing`, actual choice `wait_and_recheck`: 4 trials.
- damaged, oracle reason `policy_missing`, actual choice `replace`: 4 trials.

### Simulated-clock operations

The sweep detected 1/1 new cases before customer contact. The policy resolved 1/1 cases. Median simulated elapsed time was 60 seconds. Staff filed 1 claim and the fictional carrier accepted 1, recording €29.00 recovered.

### Customer draft review

The model judge returned valid scores for 32/60 fictional drafts across the product templates and scripted controls. Human labels are still needed to estimate agreement. [Local annotation instructions](development.md#label-the-m6-fictional-staff-drafts).

Reproduce an arm with `uv run --locked --all-groups python -m evals.run --config rules --split heldout --trials 4 --out runs/rules.jsonl --resume` against disposable PostgreSQL. Large and local inference require the provider setup in the development guide. The free-form sample uses `--limit 20`. Settled Bedrock cost estimates are retained per run with their catalog rates.

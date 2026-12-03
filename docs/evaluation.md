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

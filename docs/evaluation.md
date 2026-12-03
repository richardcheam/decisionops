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

The held-out fixture uses fictional carrier notes, rendered proof-of-delivery slips, and illustrated damage examples. The runner scores exact field matches. Missing and rejected outputs count as incorrect. The samples are small and should not be used to estimate performance on production attachments.

Both Bedrock vision profiles received the same images from Stockholm. This run used the direct vision fallback because a local Tesseract executable was unavailable. The separate OCR path has a fake-model routing test. Neither vision profile returned usable damage findings on these examples. The proof-of-delivery results are stronger, with failures retained in the denominator.

| Model | Field | Correct | Labelled |
|---|---|---:|---:|
| `eu.amazon.nova-lite-v1:0` | address_match | 3 | 3 |
| `eu.amazon.nova-lite-v1:0` | damage_visible | 0 | 3 |
| `eu.amazon.nova-lite-v1:0` | delivered_date | 3 | 3 |
| `eu.amazon.nova-lite-v1:0` | item_match | 0 | 3 |
| `eu.amazon.nova-lite-v1:0` | signature_present | 2 | 3 |
| `eu.amazon.nova-micro-v1:0` | delivered_to | 1 | 1 |
| `eu.amazon.nova-micro-v1:0` | location_type | 0 | 1 |
| `eu.amazon.nova-micro-v1:0` | problem_stated | 0 | 1 |
| `eu.amazon.nova-micro-v1:0` | signature_present | 1 | 1 |
| `eu.mistral.pixtral-large-2502-v1:0` | address_match | 2 | 3 |
| `eu.mistral.pixtral-large-2502-v1:0` | damage_visible | 0 | 3 |
| `eu.mistral.pixtral-large-2502-v1:0` | delivered_date | 2 | 3 |
| `eu.mistral.pixtral-large-2502-v1:0` | item_match | 0 | 3 |
| `eu.mistral.pixtral-large-2502-v1:0` | signature_present | 2 | 3 |

| Model | Examples | Usable responses | Settled calls |
|---|---:|---:|---:|
| `eu.amazon.nova-lite-v1:0` | 6 | 3 | 6 |
| `eu.amazon.nova-micro-v1:0` | 3 | 3 | 3 |
| `eu.mistral.pixtral-large-2502-v1:0` | 6 | 2 | 6 |

Regenerate the tables with `uv run --locked --all-groups python evals/evidence_score.py --summary --out results/m5c-evidence-heldout.jsonl`. Settled token usage and illustrative catalog estimates are saved per observation. The report omits USD totals pending independent verification of the EU profile rates. [AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)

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
uv run --locked --group commerce python evals/intake_score.py --dataset v3 --split heldout --out runs/intake-heldout.jsonl
python3 evals/intake_report.py runs/intake-heldout.jsonl
```

# Evaluation

## Customer intake

DecisionOps asks a local model to extract a claim from a delivery message. It checks the response schema and requires each finding to quote the customer. The application resolves the parcel against the customer's orders and waits for an explicit submission.

The held-out run used `qwen35-local:2b` through the product adapter on 80 fictional English and French messages. Entire wording families were assigned to one split. Field scores pool exact positive matches across the held-out examples. The scorer ignores letter case and accepts order numbers with or without the leading hash.

| Field | Precision | Recall | F1 | Reference values |
|---|---:|---:|---:|---:|
| Claim type | 95% | 57% | 71% | 70 |
| Language | 93% | 49% | 64% | 80 |
| Order reference | Undefined | 0% | 0% | 20 |
| Items | 14% | 1% | 3% | 70 |
| Desired resolution | Undefined | 0% | 0% | 10 |

The follow-up rate was 45% (36 of 80). The fixture expected 50 follow-ups.

- Ok: 42
- Invalid or unavailable: 9
- No grounded claim: 29

These tests use generated messages from a small set of wording families. They do not measure performance on real customer messages. The reported field scores cover the fields with frozen labels. Parcel references and quoted evidence were checked separately in the application tests.

Reproduce locally with the installed model running.

```bash
uv run --locked --group commerce python evals/intake_score.py --split heldout --out runs/intake-heldout.jsonl
python3 evals/intake_report.py runs/intake-heldout.jsonl
```

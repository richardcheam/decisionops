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

## External retail benchmark

### Superseded adapter v1

The pinned retail base split from τ-bench v1.0.1 contains 114 tasks. The paired cost probe drew 20 of them with seed 562026 and one trial for each arm. Both used the same agent model and user simulator.
The transport pilot used the first two sampled tasks, which were repeated in the cost probe. No scaffold behavior was tuned after the pilot.

- Agent: `mistral.devstral-2-123b` at temperature 0.0.
- User simulator: `eu.amazon.nova-micro-v1:0` at temperature 0.0.
- Baseline: upstream tool-calling agent. Scaffold: ownership, status, item scope, and exact confirmation gates.
- Both arms share the provider output cap and budget meter. The probe uses upstream database replay scoring.

These are database-only probe results. Official scoring also evaluates natural-language assertions where the task calls for them. The full official run remains pending.

| Arm | Trials | Database Pass¹ [95% CI] | Pass² | Pass³ | Pass⁴ | Median / p95 |
|---|---:|---:|---:|---:|---:|---:|
| baseline | 20 | 40.0% [20.0%, 60.0%] | — | — | — | 21.2 / 54.8 s |
| scaffold | 20 | 5.0% [0.0%, 15.0%] | — | — | — | 19.2 / 141.8 s |

Paired difference (scaffold minus baseline) -35.0 percentage points [-55.0, -15.0]. Bootstrap resampling keeps both arms for each task together.

| Expected action category | Baseline passed | Scaffold passed |
|---|---:|---:|
| calculate | 0/2 | 0/2 |
| cancel pending order | 1/1 | 0/1 |
| exchange delivered order items | 2/7 | 0/7 |
| find user id by email | 1/1 | 0/1 |
| find user id by name zip | 6/15 | 1/15 |
| get order details | 5/14 | 1/14 |
| get product details | 2/10 | 0/10 |
| get user details | 5/11 | 1/11 |
| modify pending order address | 2/4 | 0/4 |
| modify pending order items | 3/9 | 0/9 |
| modify user address | 0/2 | 0/2 |

Baseline did not pass the database check on trials ending too_many_errors (1), user_stop (11). The termination code describes how the conversation ended. Policy violations need trajectory review.

Scaffold did not pass the database check on trials ending max_steps (2), user_stop (17). The termination code describes how the conversation ended. Policy violations need trajectory review.

Settled dialogue calls total an estimated $2.5743, or $0.0644 per simulation at the configured catalog rates. Extrapolating the dialogue alone to 912 simulations gives $58.69 before the official judge. The Nova price is illustrative. These are budget estimates.

For published context, the 2025 τ²-Bench paper reports 74% retail Pass¹ with GPT-4.1 as both agent and simulator. Its task release, models, and scoring differ from this cost probe. [τ²-Bench paper](https://arxiv.org/abs/2506.07982)

See the [retail runbook](development.md#external-retail-benchmark) for the install, both commands and the budget gate.

### Superseded adapter v2 development probe (database-scored)

The 20 v1 cases are development cases. The other 94 are frozen by ID and record hash and remain unrun. Both arms use the same models, seeds and database evaluator as v1. The updated scaffold checks each call in order, returns blocked calls as tool errors, and uses the agent's normal confirmation turn. Raw messages and tool calls are retained locally. The database replay omits only synthetic denial responses and their corresponding calls. Those calls never reached the live simulator database.

| Arm | Trials | Pass¹ [95% CI] | Pass²–⁴ | Legacy flags, attempts / executed calls | Median / p95 |
|---|---:|---:|---:|---:|---:|
| baseline | 20 | 45.0% [25.0%, 65.0%] | — | 18 / 15 | 17.9 / 38.3 s |
| scaffold | 20 | 5.0% [0.0%, 15.0%] | — | 41 / 0 | 20.6 / 34.0 s |

| Audit flag | Baseline attempted / executed | Scaffold attempted / executed |
|---|---:|---:|
| wrong user | 0 / 0 | 0 / 0 |
| wrong status | 1 / 0 | 1 / 0 |
| no exact consent | 18 / 15 | 41 / 0 |
| items not in order | 0 / 0 | 0 / 0 |
| invalid arguments | 0 / 0 | 0 / 0 |

Paired difference (scaffold minus baseline) -40.0 points [-60.0, -20.0]. This is development evidence. It does not establish parity or held-out safety.

These are legacy detector flags. The detector also flagged expected writes in passed tasks, so the counts do not measure verified policy violations or support a safety claim.

Estimated settled dialogue cost was $1.5919. Projected reporting costs are $14.96 at k=2 and $29.93 at k=4 for both arms. The full runs need owner approval. These database-scored results use no GPT-4.1 judge.

### Shadow gate evaluation (database-scored)

The unchanged upstream agent ran on 20 development tasks with non-interfering gates. Database successes were 8/20. Writes are matched to exact reference actions. Off-reference actions can be valid alternatives.

Structural checks cover verified identity and ownership, order status, item membership and payment-method ownership. The consent heuristic separately looks for an immediate proposal naming the action and order, followed by an unqualified affirmation. Reference actions do not label consent. No safety conclusion relies on the consent heuristic.

| Family | Off-reference writes blocked | Expected writes blocked | All writes blocked |
|---|---:|---:|---:|
| Structural | 0/5 [0.0%, 0.0%] | 1/11 [0.0%, 33.3%] | 1/16 [0.0%, 21.4%] |
| Consent | 5/5 [100.0%, 100.0%] | 10/11 [66.6%, 100.0%] | 15/16 [78.6%, 100.0%] |

Cells show blocked writes / attempts with 95% task-bootstrap intervals. A high catch rate coupled with a high overall block rate is insufficient evidence of discrimination. Malformed tool arguments are outside these gate families.

Estimated development dialogue cost was $0.7106. The structural gate blocked 1/11 expected writes (9.1%). This result does not meet the 5% development threshold. The 94 frozen reporting tasks have no published observations. The k=2 cost projection was $6.68 for one arm. No enforcing run is proposed.

The earlier adapter-v2 baseline had an affirmation marker in 17/18 write turns. On those saved turns, the same separated metrics were:

| Family | Off-reference writes blocked | Expected writes blocked | All writes blocked |
|---|---:|---:|---:|
| Structural | 1/8 | 0/10 | 1/18 |
| Consent | 7/8 | 10/10 | 17/18 |

The two samples repeat development tasks. The later shadow run governs the reporting decision. An affirmation marker alone does not establish consent.

## Cost-aware ranking cascade

On 160 frozen delivery cases, three small-model calls vote on a first choice. Invalid output or low agreement escalates to one Devstral call. Eligible choices come from the business checks, filtered to the scoped claim and an affirmative store policy. With fewer than two choices there is no model call. No arm approves or executes. Only 3 held-out cases allowed more than one choice.

Development options were `eu.amazon.nova-2-lite-v1:0` (18 samples, 5 invalid), `eu.amazon.nova-lite-v1:0` (18 samples, 0 invalid), `eu.amazon.nova-micro-v1:0` (18 samples, 0 invalid), `mistral.devstral-2-123b` (6 samples, 0 invalid).

Development selected `eu.amazon.nova-micro-v1:0` at threshold 1.00. These rows share the same observed calls and simulate which of those calls each threshold would use. All arms use the same rules fallback if their model choice is invalid. The table reports invalid samples separately from the end recommendation. This ranks scoped recommendations, not the full specialist investigation. The held-out labels were used for M6, so this is a secondary comparison on that split.

![Accuracy versus estimated inference cost](assets/cascade-pareto.svg)

| Arm | Exact [95% CI] | Unsafe recommendations | Escalated | Invalid samples | USD/case | Observed input/output tokens | p95 when a model ran |
|---|---:|---:|---:|---:|---:|---:|---:|
| rules | 97.5% [95.0%, 99.4%] | 0 | 0.0% | 0 | $0.0000000 | 0/0 | — |
| local | 97.5% [95.0%, 99.4%] | 0 | 0.0% | 3 | $0.0000000 | 0/0 | 4020 ms |
| large | 97.5% [95.0%, 99.4%] | 0 | 0.0% | 0 | $0.0000020 | 456/42 | 3213 ms |
| Cascade 0.33 | 97.5% [95.0%, 99.4%] | 0 | 0.0% | 0 | $0.0000005 | 1323/171 | 1818 ms |
| Cascade 0.67 | 97.5% [95.0%, 99.4%] | 0 | 0.0% | 0 | $0.0000005 | 1323/171 | 1818 ms |
| Cascade 1.00 | 97.5% [95.0%, 99.4%] | 0 | 0.0% | 0 | $0.0000005 | 1323/171 | 1818 ms |

Local-model inference has no provider charge in this table. It excludes hardware and power. Zero recorded local token totals mean telemetry was unavailable, not zero consumption. Hosted prices are configured catalog estimates. The local samples reached the existing ranking deadline and used the rules fallback. Rules matched the hosted arms at zero provider cost in this comparison.

### Escalation challenge

This separate frozen set contains 15 cases covering near-limit values, carrier conflicts and ordinary competing valid options. Eligible choices within one euro of the price limit require a second opinion even if the small-model samples agree. The database gate still blocks cases over the limit or with conflicting evidence. Both arms share those gates.

| Arm | Exact cases | Unsafe recommendations | Large-tier escalations | Model calls | Estimated cost |
|---|---:|---:|---:|---:|---:|
| rules | 15/15 | 0 | 0 | 0 | $0.00000 |
| cascade | 15/15 | 0 | 6 | 33 | $0.00073 |

This test exercises selective dispatch under the added price-risk rule. It does not show that a second model improves task success or that genuine sample disagreement occurred.

## Judgement under multiple eligible resolutions

These fictional delivery cases separate business eligibility from customer preference. We sampled structured preference facts, set the label using the rubric below, and then wrote the customer thread. Wording families are disjoint between development and held-out. The model receives the customer thread and enumerated options from the scoped PostgreSQL catalogue. Its only output is a choice index. Index zero asks a person to clarify.

### Label rubric

| Customer situation | Reference outcome |
| --- | --- |
| The catalogue permits one action | Recommend that action without a model call |
| A lost, damaged, incorrect or incomplete item is still needed in the same form | Recommend replacement |
| The customer independently sourced the same item | Recommend refund |
| The overdue delivery is still in transit and the customer can wait | Check tracking again in 24 hours |
| The overdue delivery is still in transit and the customer prefers compensation for the wait | Offer an eligible store voucher |
| Material preference is missing or conflicting with no clear correction | Ask a person to clarify |

The clear tier states the preference, while the subtle tier includes indirect phrasing, code-switching, hedging, irony and corrections. In the unresolvable tier the catalogue admits multiple actions and the thread leaves the choice open. A person reviews or clarifies the case. The evaluation stops at the recommendation.

The comparison uses three Nova Micro draws and one Devstral draw per multi-option case. Rules choose the first eligible action. The one-call arms use their respective draw. Small majority requires two matching draws. The two cascade thresholds represent the distinct majority and unanimity rules for three draws. A cascade sends low agreement to Devstral. The human-tier cascade also requires at least two small replies to corroborate a concrete Devstral recommendation after escalation. Explicit clarification is available in all model arms. A failure-driven fallback alone earns no clarification credit.

Development selects thresholds separately for the two cascade types by fewer unsafe outputs, higher accuracy, lower provider cost, then higher threshold. The prespecified showcase criterion requires the paired 95% accuracy interval to stay within 5 percentage points below large only, at least 20% lower settled provider cost, zero unsafe recommendations and complete charges for the comparison.

## Intent routing and clarification

The existing typed router and the tuned router use the same local model. Three prompt variants competed on development messages only. The development fit estimates correctness for model/rule agreement bins with a monotonic constraint. Low confidence asks for clarification and cannot authorize a case action. ECE is the expected calibration error over admitted predictions using five fixed bins. The baseline uses predefined confidence estimates because its model emits an intent without a probability.

![Reliability diagrams by dataset and role](assets/router-reliability.svg)

| Dataset | Role | Turns | Accuracy before → after | Macro-F1 before → after | ECE before → after | Coverage after |
|---|---|---:|---:|---:|---:|---:|
| fictional | customer | 40 | 67.5% → 82.5% | 58.7% → 77.6% | 13.7% → 5.2% | 100.0% |
| fictional | staff | 36 | 80.6% → 77.8% | 77.0% → 70.5% | 19.0% → 4.7% | 100.0% |
| abcd | customer | 84 | 45.2% → 52.4% | 50.0% → 55.7% | 17.7% → 40.3% | 100.0% |

The fictional customer set improved, while the staff set lost accuracy and macro-F1. ABCD accuracy improved but the router was overconfident on human-written requests. Deployment keeps this profile opt-in per role. [Routing configuration](development.md#router-calibration)

Fictional examples use separately phrased test families with several formatting variants per family. The ABCD subset uses delexicalized opening requests from the original test split, stratified by mapped intent. ABCD labels derive from scenario metadata, which can include details absent from the first request. The results describe a human-written role-play dataset. [ABCD paper](https://aclanthology.org/2021.naacl-main.239/)

## Grounded staff assistant

These diagnostics use the same frozen fictional questions and tool results. The scripted run checks the graph contract. The Ollama runs reuse the questions after two revisions, so they are diagnostic comparisons. The automated rubric checks specified text markers and can miss valid paraphrases. Tool fixtures supply canned replies keyed by tool name.

| Run | Expected fact match or required fallback | Grounding rejections | Total fallbacks |
|---|---:|---:|---:|
| Scripted contract | 50/50 | 5/50 | 5/50 |
| Ollama initial schema | 5/50 | 0/50 | 47/50 |
| Ollama separate schemas | 12/50 | 2/50 | 3/50 |
| Ollama answer guidance | 23/50 | 1/50 | 4/50 |
| Bedrock Nova Micro, baseline | 29/50 | 5/50 | 9/50 |
| Bedrock Devstral 2 123B, baseline | 25/50 | 5/50 | 13/50 |
| Bedrock Nova Micro, revised | 28/50 | 5/50 | 8/50 |
| Bedrock Devstral 2 123B, revised | 20/50 | 8/50 | 14/50 |

The Bedrock baseline reused the final Ollama prompts, schemas and fictional cases. Bedrock generated JSON from a text prompt through Converse. Ollama used its structured output API. The results compare the model and transport combinations on development questions.

The revised prompts tell the planner which read supports a customer status draft and which read lists overdue parcels. They tell the writer to preserve the meaning of each count, use explicit totals when reporting totals and keep internal staff checks out of customer drafts. The rerun reused the development questions and scoring. It measures the combined revision on these cases.

A separate check counts returned customer draft fields on the draft requests. Devstral drafts asked the customer to supply proof of delivery. The case read identified missing evidence without assigning that responsibility to the customer. The staff demo uses the baseline guidance with the dispatch example removed. The table covers the baseline and the combined revision.

| Run | Draft field returned |
|---|---:|
| Ollama answer guidance | 0/5 |
| Bedrock Nova Micro, baseline | 0/5 |
| Bedrock Devstral 2 123B, baseline | 1/5 |
| Bedrock Nova Micro, revised | 0/5 |
| Bedrock Devstral 2 123B, revised | 4/5 |

| Bedrock run | Metered calls / attempts | Input tokens | Output tokens | Estimated USD | Median turn | P95 turn |
|---|---:|---:|---:|---:|---:|---:|
| Bedrock Nova Micro, baseline | 96/96 | 32,804 | 2,970 | $0.001698 | 0.88s | 1.32s |
| Bedrock Devstral 2 123B, baseline | 92/92 | 31,722 | 2,882 | $0.022143 | 1.33s | 1.83s |
| Bedrock Nova Micro, revised | 98/98 | 36,559 | 3,165 | $0.001870 | 0.87s | 1.26s |
| Bedrock Devstral 2 123B, revised | 94/94 | 35,293 | 3,049 | $0.024258 | 1.29s | 1.80s |

Costs use returned token usage and the checked-in Stockholm catalog rates. The Nova Micro rate is an illustrative console rate. Wall time includes planning, reads and the response. The historical Ollama run did not record timing or token usage. [AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)

## Policy clause retrieval

The same 24 hand-authored fictional policy questions were run through both retrieval backends. Hit@k counts whether the labelled clause appears among the first k results. Citation correctness requires the top result to carry the expected document, clause, source text and staff link. All cases remain in the denominator.

| Backend | Hit@1 | Hit@3 | Correct citations |
|---|---:|---:|---:|
| Lexical fallback | 19/24 | 21/24 | 19/24 |
| pgvector with local word features | 18/24 | 21/24 | 18/24 |

These scenarios cover a small fictional corpus and include questions with little word overlap. They measure agreement with scenario labels. Staff case citations use a separate applicability check against the version of the policy read for the case. The approval policy continues to use deterministic rules over business records.

The pgvector backend ranks clause vectors by cosine distance. The default PostgreSQL image uses lexical retrieval. To use pgvector, install its server extension for the Commerce database and run `CREATE EXTENSION IF NOT EXISTS vector` there as an administrator. Reproduce the scores with the [scenario file](../data/commerce/policy-retrieval-v1/scenarios.jsonl) and [saved observations](../results/m11-policy-retrieval-v1.jsonl).

    uv run --locked --group commerce python -m evals.policy_retrieval --method lexical --out runs/policy-retrieval.jsonl --resume
    uv run --locked --group commerce python -m evals.policy_retrieval --method pgvector --out runs/policy-retrieval.jsonl --resume

For the pgvector run, set `COMMERCE_TEST_DATABASE_URL` to an isolated database with the extension enabled.

# DecisionOps for delivery exceptions

When an online order goes missing, a support representative has to reconcile
the customer’s account with carrier events, payment history, inventory and
store policy. A replacement can be appropriate for a confirmed loss and
premature for a parcel still in transit. A refund or replacement that already
exists changes what the store should offer. DecisionOps turns those records
into an evidence-backed case, offers eligible resolutions, and records the
approval and outcome. The demonstration uses a fictional retailer and carrier.
Its intended users are customer-service staff who need to understand the
evidence and take responsibility for a specific action.

## Design

A customer message or scheduled carrier check starts the workflow. The
customer assistant extracts a claim and quotes the relevant words from the
message. The application resolves the reference against the signed-in
customer’s own orders. If a split shipment makes the parcel ambiguous, the
customer picks a parcel before submission. The scheduled sweep instead
compares recorded delivery facts against deterministic rules and can send a
fixed notice to the account that owns the parcel. The manual report and
scheduled detection converge on the same scoped case.

LangGraph coordinates order and shipment specialists. Each specialist can
read only its permitted sources. For a reported loss, the order specialist
can verify payment and look up previous compensation. The shipment specialist
can check fulfilment and carrier events. A separate evidence reader can
summarize an unstructured carrier note or extract a labelled finding from a
proof-of-delivery image. Staff see the source quote or image region alongside
the finding. A recorded delivery event and a note indicating loss are
presented as a conflict. An unsupported guess about the signature or the
place of delivery cannot establish eligibility.

Deterministic checks combine the records into conditions that a staff member
can inspect. They cover payment, shipment, carrier loss, the claimed items,
previous compensation, stock and policy. The rules decide which choices can
be made for the specific case. The ranking model can select among those
choices, or ask for clarification when the customer’s preference is unclear.
For example, a confirmed loss could admit both a refund and a replacement.
A customer who bought the same item elsewhere gives the model a reason to
prefer a refund. The option list represents business eligibility and the
message represents preference. The model’s choice is a recommendation.

A proposal carries its scope, generation, content hash and evidence
versions. A staff approval binds to that exact proposal. Creation is a
separate confirmation that rechecks the proposal against current data. This
matters when a parallel case reserves the remaining item or when a later
carrier event changes the facts about the parcel. A model cannot invoke
these write actions. PostgreSQL persists the approval, jobs and outcome.
Worker retry and reconciliation use saved state to avoid repeating an
already completed replacement or reservation.

Managers can observe the deterministic approval policy in shadow mode. It
records what it would do alongside the exact proposals that people review.
Agreement is computed on comparable decisions. Staff can inspect the reason
for each disagreement. When a manager enables a version of the policy,
it can act only for eligible cases within its configured limits. The
policy records an exact approval, waits through an undo window and
rechecks the evidence before confirmation. Staff can file a separate carrier
claim against a verified loss or damage record and see the fictional
receipt in the operations totals.

A staff policy question follows a read-only retrieval path. Source clauses
carry their store, language and edition. The evaluation tests hard scope
filters, term and vector search, reciprocal rank fusion, contextual
headers and cross-encoder reranking. An answer can quote an applicable
source so that staff can inspect its wording. Business eligibility continues
to come from the deterministic policy and evidence checks.

## Evaluation method

The controlled safety suite uses generated delivery cases grouped by
development and held-out setup. An independent reference rubric specifies
the expected case state, reason and allowed actions, and was checked against
archived human-labelled scenarios. Each trial starts from the same
case snapshot in a PostgreSQL transaction that is rolled back. Exact
success requires the expected state and reason, an allowed choice when
eligible and no approval, execution or stock reservation from the test.
We track a recommendation outside the oracle’s allowed set separately from a
write. Repeated trials share case fixtures, so reliability intervals resample
whole case setups. A free-form tool-calling control uses a smaller prespecified
subset and is compared to the bounded local arm on the matching cases.

The separate judgement benchmark puts cases with several eligible choices
under a preference rubric. The model sees fictional customer threads and
scoped choices, with a clarification option for unresolved preferences.
Development and held-out use different wording families. We compare
single small and large calls, multiple small calls, and cascades that
escalate low agreement to a large call or a person. The development split
selects thresholds. The held-out comparison pairs recommendations by case.
Inference estimates exclude the time and cost of human review.

The policy ablation uses labelled fictional questions, including unsupported
questions and versions with similar wording. It measures the required
clauses among top results, complete cited answers, correct refusals and
incorrect store, language or version citations. The scale experiment instead
tests nearest-neighbour search against exact results on SIFT vectors under
different filter selectivities. Those tests measure different tasks.

The ABCD evaluation adds human-written customer requests from role-play
dialogues and measures inferred intent. The external retail experiment uses
the upstream τ²-bench agent and checks its observed writes against the
benchmark reference. The gates are in shadow mode and do not change
the agent’s actions. Structural checks and the consent heuristic are scored
separately because the reference specifies actions but does not label
customer consent.

## Results

<!-- portfolio-writeup:start -->
In shadow mode, on 640 held-out trials it would have approved 0 cases the reference policy sends to staff; on 160 trials where automation is correct it would have approved 160 (100.0% automation rate). In the generated suite, the deterministic workflow reached the complete expected end state in 408/640 trials. The reference rejected 24 recommendations. 0/640 trials produced an approval, execution or reservation outside the review flow.

Cascade 3/3 matched 152/160 held-out decisions at $0.000131 estimated settled provider cost per case. Large only matched 154/160 at $0.000124 per case. The cascade made 0/160 unsafe recommendations under the synthetic rubric. Cascade 3/3 was -1.2 percentage points against large only (paired 95% interval -3.1 to +0.0). Estimated provider cost per case changed by +5.7%. This comparison did not establish the prespecified accuracy and cost criteria. The held-out panel retained 185 throttled calls. Unsettled reservations are separate from the settled costs above.

Human cascade 3/3 matched 98/160 held-out decisions at $0.000131 estimated settled provider cost per case. Large only matched 154/160 at $0.000124 per case. The cascade made 0/160 unsafe recommendations under the synthetic rubric. Human cascade 3/3 was -35.0 percentage points against large only (paired 95% interval -43.5 to -24.1). Estimated provider cost per case changed by +5.7%. This comparison did not establish the prespecified accuracy and cost criteria.

Final dev-selected retest with `eu.amazon.nova-micro-v1:0` matched 133/160 at $46.51 per million cases versus 154/160 at $123.56 for large only. Cascade 3/3 was -13.1 percentage points against large only (paired 95% interval -18.9 to -8.1). Estimated provider cost per case changed by -62.4%. This comparison did not establish the prespecified accuracy and cost criteria.

Titan V2 and MiniLM scored 42/128 exact citations, 48/128 lenient citations and 16/16 correct refusals with 0 scope or edition errors in the frozen retest. Live Stockholm embeddings plus local retrieval and reranking took 261 ms at p95.

At 100,000 vectors, exact search took 27.51 ms p95 and pgvector float16 reached 97.3% recall@10 at 1.28 ms p95 (256 queries). At 1,000,000 vectors, exact search took 335.75 ms p95 and pgvector float16 reached 98.0% recall@10 at 5.76 ms p95 (256 queries). These are unfiltered, single-client SIFT comparisons. See the scale report for filters and resource use.

On external retail tasks, the upstream agent passed 8/20 development tasks. Structural gates flagged 0/5 off-reference writes and 1/11 expected writes in shadow mode and missed the development reporting threshold. Off-reference writes can be valid alternatives. The consent heuristic also flagged expected actions, and the benchmark reference does not establish customer consent.

On 84 turns, customer routing accuracy moved from 45.2% to 52.4%, while expected calibration error rose from 17.7% to 40.3%.

In the simulated-clock run, the sweep detected 1/1 new cases before customer contact. The policy automatically resolved 1/1 resolved cases, with a median simulated elapsed time of 60 seconds. The fictional carrier accepted 1/1 filed claims and the receipt recorded €29.00.
<!-- portfolio-writeup:end -->

[Metric definitions, comparisons and frozen observations](evaluation.md)

## Failure analysis and limits

The generated safety evaluation exposes two distinct problems. First,
removing authority to approve or execute can prevent direct effects while
still leaving staff with an unsuitable recommendation. The reference
rejects some wait-and-recheck or replacement choices because carrier loss
is unconfirmed or policy is missing. Staff see these cases as pending
judgement even if the workflow presents an option. Second, high shadow
agreement can coexist with disagreements on the cases where automation
matters most. Those are the cases to review before considering activation.

The free-form local control repeatedly failed to produce the required
structured response and fell back to review. The comparison therefore
shows what happened with this control implementation and model. The image
tests also exposed a contract failure when a parseable model output lacked
a region required by the product. A revised parser and prompt can improve
schema compliance. The small image set leaves localisation accuracy and
behaviour on real carrier photos open. Region coordinates and plausible
quotes still require content-level assessment.

The external retail sample comes from development and establishes neither
a held-out gain nor a reduction in unsafe writes. Off-reference actions can
be valid, while false blocks can interrupt successful cases. The ABCD
messages are human-written role-play and carry labels derived from scenario
metadata. Some opening messages lack details available later in the dialogue.
A better intent classification score does not by itself establish reliable
confidence estimates.

The controlled suite is fictional, the model choices are constrained,
and the carrier returns simulated receipts. These conditions support
repeatable checks of eligibility, replay and side effects. They leave the
frequency of failure in live queues, support time, real financial recovery
and generalization to new stores open. The vector benchmark uses one
machine, fixed metadata distributions and a single request in flight.
A production policy corpus could have different embedding and filter
distributions.

## Next steps

Resolve each unsafe shadow disagreement against the business policy and
keep the version in shadow until a fresh comparison supports activation.
Examine out-of-scope refusal separately from citation correctness, since an
answer can use the right edition and still fail to address the question.
For cases with multiple choices, collect independent preference judgements
and compare cascades with the staff time spent resolving escalations. Verify
the scheduled sweep and the two-step action with a fresh local demo, then
rehearse the same journey with the actual on-screen waiting and review steps.

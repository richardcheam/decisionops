# Delivery exception workflow

The browser talks to FastAPI. PostgreSQL holds the orders, carrier events, case
history, evidence, approval and replacement records. The API authenticates
customers and staff separately. Every case is attached to one store and parcel.

<!-- workflow-diagram:start -->

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	intake(intake)
	coordinator(coordinator)
	order(order)
	shipment(shipment)
	join(join)
	legacy(legacy)
	review_gate(review_gate)
	creation_gate(creation_gate)
	execute(execute)
	notify(notify)
	customer_intake(customer_intake)
	__end__([<p>__end__</p>]):::last
	__start__ -.-> customer_intake;
	__start__ -.-> intake;
	coordinator -.-> order;
	coordinator -.-> shipment;
	creation_gate -.-> __end__;
	creation_gate -.-> execute;
	execute -.-> __end__;
	execute -.-> notify;
	intake -.-> coordinator;
	intake -.-> legacy;
	join -.-> __end__;
	join -.-> review_gate;
	legacy -.-> __end__;
	legacy -.-> review_gate;
	order --> join;
	review_gate -.-> __end__;
	review_gate -.-> creation_gate;
	shipment --> join;
	customer_intake --> __end__;
	notify --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

<!-- workflow-diagram:end -->

Delivery events enter through `decisionops/store/delivery.py`. `decisionops/chat/customer.py` checks ownership and
files reports. `decisionops/agents/investigation_worker.py` queues evidence checks and
`decisionops/agents/graph.py` plans and dispatches Order and Shipment specialists in parallel. The evidence rules
live in `decisionops/domain/read_tools.py` and `decisionops/agents/evidence.py`. A model can select scoped
reads through these tracks. Python evaluates the seven eligibility conditions.

`decisionops/domain/cases.py` binds approval to a proposal's generation and content hash.
`decisionops/domain/execution.py` rechecks the approved operation, reserves stock and writes one
replacement. The notify node publishes a verified checkpoint outcome. The case page shows the
saved result after reconciliation. Creation
sets an item aside. Shipment requires a later carrier update.

Workers use leases and PostgreSQL checkpoints. An expired lease can be reclaimed,
and the saved replacement and reservation prevent a replay from repeating effects.

The approval and creation gates read the saved review and confirmation job.
The checkpoint keeps the workflow position across processes without storing a
worker lease. The legacy branch projects existing rules jobs and simulated
Decisions runs through the same gates. Regenerate the diagram with
`.venv/bin/python scripts/export_workflow_diagram.py`.

## Approval policy, detection and recovery

Managers can leave the policy off, observe it in shadow mode, or enable it.
Shadow mode records what the current policy would do for each completed check.
The agreement rate uses exact proposals that also received a human review.
When enabled, the worker can approve a low-value, clearly evidenced loss.
It records the policy version, proposal hash and undo deadline. A separate worker
tick confirms the approved action after the deadline and rechecks the proposal
against current evidence. A changed proposal, payment, carrier or stock record
can stop the action. The case returns to staff for review.

The investigation worker scans for new parcel problems every 15 minutes. Staff
can also choose **Run sweep now** in **Operations**. The first scheduled run
leaves existing seeded cases for staff to handle. New cases enter the same
bounded investigation queue. Owners with an order reference receive a fixed
in-app notice when the sweep detects a problem before a customer report.

Staff can review and file a claim with the fictional carrier from a case. The
draft uses the parcel and verified loss or damage evidence. Filing checks the
current draft hash and saves one receipt. Operations totals come from saved
cases, completed actions and carrier receipts. No carrier claim in the demo
represents a transfer of real money.

The weekly insights group shipments by Paris dispatch week, carrier and city.
The current dispatch week is still in progress. The previous four weeks provide
a baseline. Small groups can appear in the report without an anomaly flag.
In model mode, the model can summarize the aggregates. The application rejects
unrecognized numbers, dates and order references and uses a summary built from
the saved counts if generation fails.

## Policy retrieval and proposal binding

Deterministic rules decide eligibility from payment, shipping and other saved
business records. A new proposal records the version of the policy row and
the governing clause IDs where a matching clause is documented. The same
proposal hash still binds the requested items and source versions. A previous
approval retains its original hash and is checked against the original
document shape and current evidence versions.

The staff assistant and MCP can search the store's policy documents. The query
filters the store, preferred language and active policy edition before ranking.
A selected case also binds the lookup to the policy version for that order
and the case date. The ordinary demo activates only the edition enforced by
its policy row. The additional editions and stores are indexed in disposable
benchmark databases. The assistant quotes sourced clauses with their IDs. It
keeps the previous policy question for recognised follow-ups. A query with
no admitted clause gets a refusal.

Policy chunks are whole clauses. PostgreSQL stores the text, edition and date
alongside the case database. It can apply those filters in the same query on
either side of hybrid search. GIN supports French and English full-text search.
The pgvector HNSW indexes use half-precision vectors and cosine distance.
The product prefers the frozen Titan V2 and MiniLM selector when the current edition is fully indexed and the model is available. Full-text preserves policy lookup when those prerequisites are unavailable. A verified refusal stays a refusal.

The hybrid mode combines lexical and dense ranks with reciprocal rank fusion.
Contextual headers, multilingual reranking and parent-section context are
independently configurable. The staff rules and approval path do not read
model-generated retrieval results.

This setup avoids operating a second database for a few hundred clauses.
HyDE, GraphRAG, ColBERT and multi-hop search add models or indexing complexity
without an identified requirement from this corpus. The separate scale
benchmark measures whether a dedicated store helps at larger sizes.
[Policy evaluation](evaluation.md#policy-clause-retrieval)

## Choosing a vector engine

DecisionOps keeps pgvector so policy evidence can be versioned and filtered in the case database. A separate search service adds an index to build, synchronize, back up, and monitor.

The benchmark compared the lowest observed p95 latency among approximate settings with at least 95% mean recall@10. Values describe a single-client, local benchmark with balanced metadata filters.

| Vectors | Filter | Fastest qualifying pgvector setting | Fastest qualifying Qdrant setting |
|---:|---|---|---|
| 100,000 | No filter | pgvector float16 ef=40, 1.28 ms | Qdrant float32 ef=100, 2.40 ms |
| 100,000 | 10% region | pgvector float16 ef=100, 2.54 ms | Qdrant float32 ef=40, 2.11 ms |
| 100,000 | 1% store | pgvector float16 ef=40, 9.58 ms | Qdrant float32 ef=40, 2.09 ms |
| 1,000,000 | No filter | pgvector float16 ef=100, 5.76 ms | Qdrant float32 ef=200, 6.64 ms |
| 1,000,000 | 10% region | pgvector float16 ef=200, 10.69 ms | Qdrant float32 ef=40, 2.88 ms |
| 1,000,000 | 1% store | pgvector float16 ef=200, 46.39 ms | Qdrant float32 ef=40, 2.49 ms |

- **No filter.** No Qdrant crossover was observed up to 1,000,000 vectors.
- **10% region.** Qdrant first led at 100,000 vectors, the smallest tested size.
- **1% store.** Qdrant first led at 100,000 vectors, the smallest tested size.

The synthetic filters, SIFT descriptor distribution, and forced PostgreSQL HNSW plans limit transfer to production. Recheck with the production filter distribution and include the PostgreSQL planner's exact filtered path before deciding to operate a second engine.

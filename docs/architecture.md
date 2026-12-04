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

## Policy citations

The resolution rule still decides eligibility from saved business records. The
staff API looks up a matching clause after that decision and shows it in the
timeline and result dialog. The citation is tied to the version of the fictional
store policy. A stale check or an unknown policy version has no citation.

Retrieval ranks clause-sized passages from `data/policies/`. With the pgvector
extension installed it compares local hashed word features in PostgreSQL.
Otherwise it ranks lexical overlaps. Both run without inference calls. The
retrieved text helps staff inspect the rule and never supplies an eligibility
fact or modifies a proposal. [Policy evaluation](evaluation.md#policy-clause-retrieval)

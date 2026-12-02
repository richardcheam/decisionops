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

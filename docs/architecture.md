# Delivery exception workflow

The browser talks to FastAPI. PostgreSQL holds the orders, carrier events, case
history, evidence, approval and replacement records. The API authenticates
customers and staff separately. Every case is attached to one store and parcel.

```mermaid
flowchart LR
    A[Customer report or overdue alert] --> B[Delivery case]
    B --> C[Staff starts investigation]
    C --> D[Order checks]
    C --> E[Shipment checks]
    D --> F[Commerce checks eligibility]
    E --> F
    F --> G[Approver reviews exact proposal]
    G --> H[Approver confirms creation]
    H --> I[Worker creates and verifies replacement]
    I --> J[Customer sees the result]
```

Delivery events enter through `decisionops/store/delivery.py`. `decisionops/chat/customer.py` checks ownership and
files reports. `decisionops/agents/investigation_worker.py` queues evidence checks and
`decisionops/agents/specialist_graph.py` runs the two specialist tracks. The evidence rules
live in `decisionops/domain/read_tools.py` and `decisionops/agents/evidence.py`. A model can select scoped
reads through these tracks. Python evaluates the seven eligibility conditions.

`decisionops/domain/cases.py` binds approval to a proposal's generation and content hash.
`decisionops/domain/execution.py` rechecks the approved operation, reserves stock and writes one
replacement. The case page shows the saved result after reconciliation. Creation
sets an item aside. Shipment requires a later carrier update.

Workers use leases and PostgreSQL checkpoints. An expired lease can be reclaimed,
and the saved replacement and reservation prevent a replay from repeating effects.

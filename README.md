# DecisionOps

A customer tells an online shop their parcel never arrived. DecisionOps helps staff
check the carrier’s records, see whether the customer already received a refund or
replacement, and find out whether the item is in stock.
When the records support a replacement, an authorized staff member approves it
and separately confirms creation.

## Agents and tools

| Role | What it handles |
|---|---|
| Customer chat router | Own order, tracking and missing-parcel reports |
| Staff chat router | Delivery questions, case status and investigation |
| Order specialist | `payment`, `compensation_history` |
| Shipment specialist | `fulfilment`, `carrier_loss` |
| LangGraph coordinator | `order_manifest`, `replacement_policy`, `inventory` |

The two chat routers select supported actions, such as checking tracking or starting
an investigation. In LLM mode, the specialists choose which of their allowed reads
to run. One Ollama model can serve both routers and both specialists. The coordinator
follows application logic. There are **seven available investigation read tools**.
Chat intents route messages, tool reads check records, and model calls select actions.
Staff approval and confirmation are separate actions in the app.
[Architecture and code map](docs/ARCHITECTURE.md)

## Run the demo

With Docker and local Ollama running, copy `.env.example` to `.env` once if
you want to keep configuration in a file. Edit the settings as needed, then
start the shop from the checkout:

```bash
bash scripts/demo.sh
```

The script shows when the model, chat assistants, job worker, and investigation
worker are available. The specialists run when staff investigate a case.
Both links appear when the shop is ready.
It uses live local inference with `qwen35-local:2b` by default. See the
[Ollama guide](docs/LOCAL_MODEL.md) for first-time setup or a different model.
The shop records and carrier events are fictional. Run `bash scripts/demo.sh stop` to release the web port and keep your data.

Sign in as `camille` on the customer side or `visitor` on the staff side.
Both use `12345`.

### Walk through Lyon

1. Open [Customer help](http://127.0.0.1:8133/customer) and sign in as `camille`.
   Under **My orders**, open **#FR-10482**, choose **Report a problem**,
   then send the draft in **Shop support**. Keep the case reference.
2. In a separate browser profile, open the [staff workspace](http://127.0.0.1:8133/staff)
   and sign in as `visitor`. Open **#FR-10482** in **Cases** and
   match the case reference.
3. Choose **Investigate shipment**. Watch the order and shipment specialists check
   the records. Use **Ask about this case** to ask “What’s still missing?” in the assistant.
4. Review the proposal for one canvas tote. Choose **Approve replacement → Confirm approval**.
   Then choose **Create replacement → Confirm replacement** to set aside one item.
5. Look for **Replacement confirmed** in the staff workspace and the result in
   **My cases** on Camille’s account. The replacement was
   created and stock was reserved. Shipping is a separate step.

The delivery queue has two other cases.

- **Lille** (`OVERDUE`) is late and still in transit.
- **Saint-Denis** (`CONFLICT`) has conflicting carrier records and needs review.

Stay in the same shop to [authorize a return](docs/PORTFOLIO_DEMO.md#authorize-a-return)
or [check a catalog image](docs/PORTFOLIO_DEMO.md#verify-a-catalog-image).
Both use the staff workspace you already opened.

## Where to start next

| If you want to… | Open |
|---|---|
| Present the shop or repeat the demo | [Demo guide](docs/PORTFOLIO_DEMO.md) |
| Follow the workflow and find the code | [Architecture](docs/ARCHITECTURE.md) |
| Run and check a real local model | [Local Ollama setup](docs/LOCAL_MODEL.md) |
| See how rules and Ollama performed | [Local model benchmark](docs/LOCAL_BENCHMARK.md) |
| See the catalog image results | [Catalog benchmark](docs/CATALOG_BENCHMARK.md) |

See the [maintainer index](docs/ARCHIVE.md) for the SQL console, reset, deployment,
and model-free verification.

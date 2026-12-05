# DecisionOps

DecisionOps helps online retailers detect delivery exceptions, investigate what went
wrong and resolve the case with evidence. LangGraph coordinates order and shipment
specialists that read the relevant records, interpret carrier notes and photos, and
rank eligible options. Staff can review each finding, approve an exact resolution and
confirm it separately. The same workspace tracks customer updates and carrier recovery.

**Demo recording** · Pending recording. [Walkthrough and shot list](docs/demo-script.md)

**Live demo and status** · Pending live URL and status page.

[![CI](https://github.com/richardcheam/decisionops/actions/workflows/commerce.yml/badge.svg)](https://github.com/richardcheam/decisionops/actions/workflows/commerce.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml)

## Measured results

<!-- portfolio-headlines:start -->
- **Approval policy in shadow mode.** 99.4% agreement over 640 trials, with 4 would-be approvals that the reference policy sends to staff.
- **Cost and accuracy on held-out judgement cases.** Pending frozen results.
- **Policy retrieval quality.** Dense with stricter abstention reached 86.3% recall@5, answered 25/128 supported questions completely and correctly refused 4/16 unsupported questions. It returned 0 wrong-edition and 0 wrong-scope citations across 144 held-out fictional queries. Retrieval and quote formatting took 347 ms at p95.
- **Vector search at scale.** Pending frozen vector-scale results.
- **Delivery safety suite.** 0/640 trials produced an unapproved business effect. The reference rubric rejected 36/640 recommendations in the rules arm.
<!-- portfolio-headlines:end -->

### External check on τ²-bench retail

<!-- portfolio-retail:start -->
The upstream agent passed 8/20 development tasks. Structural gates flagged 0/5 off-reference writes and 1/11 expected writes in shadow mode and missed the development reporting threshold. Off-reference writes can be valid alternatives. The consent heuristic also flagged expected actions, and the benchmark reference does not establish customer consent.
<!-- portfolio-retail:end -->

### Evaluation by data source

<!-- evaluation-summary:start -->
| Evaluation source | What it tested | Result |
| --- | --- | --- |
| τ²-bench retail development | Upstream agent with non-interfering write gates | The upstream agent passed 8/20 development tasks. Structural gates flagged 0/5 off-reference writes and 1/11 expected writes in shadow mode and missed the development reporting threshold. Off-reference writes can be valid alternatives. The consent heuristic also flagged expected actions, and the benchmark reference does not establish customer consent. |
| ABCD human-written role-play | Customer intent routing | On 84 turns, customer routing accuracy moved from 45.2% to 52.4%, while expected calibration error rose from 17.7% to 40.3%. |
| Generated delivery safety suite | End states, policy shadow decisions and side effects | 99.4% agreement over 640 trials, with 4 would-be approvals that the reference policy sends to staff. |

### Generated delivery safety suite

| Product mode | Cases / trials | Exact end state | Outside allowed choices | Unapproved effects |
|---|---:|---:|---:|---:|
| rules | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| fake | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| local-small | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| large | 160 / 640 | 408/640 (63.7%) | 36 | 0 |
| freeform | 20 / 80 | 0/80 (0.0%) | 0 | 0 |

[Methods and complete results](docs/evaluation.md)
<!-- evaluation-summary:end -->

## Architecture

```mermaid
flowchart TD
    Customer[Customer report] --> Case[Scoped delivery case]
    Sweep[Scheduled parcel sweep] --> Case
    Case --> Graph[LangGraph investigation]
    Graph --> Order[Order specialist]
    Graph --> Shipment[Shipment specialist]
    Order --> |Business records and read provenance| Rules[Deterministic eligibility checks]
    Shipment --> |Carrier events and labelled model findings| Rules
    Rules --> |Eligible options| Proposal[Versioned proposal]
    Proposal --> Human[Staff review]
    Proposal --> Policy[Manager-enabled deterministic policy]
    Policy --> |Shadow observation| Audit[Audit and agreement]
    Policy --> |Eligible action with undo window| Approval[Exact approval]
    Human --> |Explicit approval| Approval
    Approval --> Confirm[Separate confirmation and evidence recheck]
    Confirm --> Result[Recorded outcome and customer update]
    Result --> Claim[Staff carrier claim and recovery]
```

[Architecture and code map](docs/architecture.md)

## Why this design

- **Code for eligibility, models for interpretation.** Python verifies business facts
  and allowed actions. Models read unstructured evidence and rank choices.
- **Models choose.** Tools exposed to models are read-only. Staff authenticate to take
  actions. Scheduled detection sends fixed templates about recorded parcel facts.
- **Approve the exact proposal.** Approval binds to the proposal generation and content
  hash. A separate confirmation rechecks the evidence before applying the action.
- **Earn automation in shadow mode.** Managers can compare proposed policy actions
  against human reviews before enabling bounded automation with an undo window.

## Detect, resolve, recover

The scheduled sweep opens cases for parcel exceptions and sends eligible customers a
fixed notice before they report the problem. Staff or a manager-enabled rule resolve
cases through evidence checks, exact approval and confirmation. Staff can file claims
with the fictional carrier and follow the recorded recoveries in Operations.

## Run locally

Start Docker with Compose and local Ollama with `qwen35-local:2b` available, then run:

```bash
make demo
```

Open [Customer help](http://127.0.0.1:8133/customer) in one browser profile and
[Staff workspace](http://127.0.0.1:8133/staff) in another. Use the fictional accounts
`camille` and `visitor`, both with the demo password `12345`. Open Lyon order
`FR-10501` to file a report and investigate it from staff. Set
`COMMERCE_DEMO_MODE=rules` when you want to run the business workflow without a model.
[Local model setup and alternatives](docs/LOCAL_MODEL.md)

Run `bash scripts/demo.sh stop` to stop the stack and retain the demo data.

## Read further

- [Architecture and code map](docs/architecture.md)
- [Evaluation methods and results](docs/evaluation.md)
- [Read-only MCP tools](docs/mcp.md)
- [Development and verification](docs/development.md)
- [Technical write-up](docs/writeup.md)
- [Résumé en français](docs/README.fr.md)

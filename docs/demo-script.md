# Two-window demo and recording shot list

**Run state** · Clean-checkout launch and automated rehearsal passed. The two-window recording is pending.

## Video order (M17: plug-in mode)

The recording follows this order. Each step names its shot; the details are below and in the
[demo guide](demo-guide.md).

1. **The problem (20 s).** A parcel is lost, the customer writes, and a person has to chase the
   shop, the carrier and the policy. Say what DecisionOps is: delivery-exception agents that plug
   into the stack you already have.
2. **The agents in the reference UI (short, about 60 s).** In `/copilot`: "What needs my attention
   today?", then "Investigate FR-10501", the evidence and citation, **Approve this exact proposal**
   and, separately, **Confirm and create replacement**. Keep the order number on screen.
3. **The same agents from an MCP client (about 60 s).** In Claude Desktop ([setup](mcp-clients.md)):
   "What needs my attention?", "Investigate FR-10502", "Give me the approval link". Open the link in
   the browser, press **Approve this proposal**, say that Claude had no such tool and approving
   created nothing, then press the second button, **Confirm and create**, on the same page.
4. **Webhook intake (about 40 s).** Run `scripts/commerce_agent_stories.py` (or show its output): a
   helpdesk message arrives signed, the case opens, `proposal.ready` is printed by the receiver
   with its approval link. Show a French damaged-parcel message landing in "needs triage" rather
   than being dropped.
5. **Under the hood (about 30 s).** The port re-read before execution (a changed order makes the
   proposal stale), the audit actors (`mcp:`, `webhook:`, `staff:`), the Langfuse trace with one
   named root per turn, and the cost line.
6. **Close (10 s).** Models choose, people act; three ways in; your shop stays the source of truth.

## Setup
For the live Bedrock recording and automatically seeded orders, use the
[owner demo guide](demo-guide.md). The rehearsal below records the earlier rules and local-model baseline.

Use a fresh checkout and an isolated Docker Compose project with the fictional
store. Start Docker with Compose and set up [local Ollama](LOCAL_MODEL.md).
Choose a free loopback port and use the same project and port for start and stop.

```bash
COMMERCE_DEMO_PROJECT=decisionops-review COMMERCE_DEMO_PORT=18133 make demo
curl --fail --silent --show-error http://127.0.0.1:18133/health
```

Open `/copilot` in the staff window and `/customer` in a separate browser profile.
Sign in as the fictional staff account `visitor` and customer `camille` with demo
password `12345`. Confirm that the staff account can open **Approval policy**. Start in Manual mode. Close credential prompts before recording.

Prime the sweep once. Prepare one new verified loss event for an eligible fictional
parcel with no existing case, as described in the [scheduled sweep acceptance
journey](../tests/test_commerce_scheduled_sweep.py). Use isolated fixture data
and note the order number and its customer. Prepare a fictional carrier note and
proof-of-delivery photo for the conflict case. Check that the selected local
evidence provider or OCR can actually read the fixture. The default local text
model by itself does not demonstrate image interpretation. Record the evidence
provider and the fixture preparation alongside the rehearsal.

## Copilot shots

| Shot | Staff types in `/copilot` | Customer window |
| --- | --- | --- |
| Attention | “What needs my attention today?” Show the grouped exceptions and the oldest case. | — |
| Investigate and resolve | “Investigate FR-10501”. Show the activity panel, the evidence and citation, then **Approve this exact proposal** and, separately, **Confirm and create replacement**. | As Camille, refresh **My cases** to show the replacement update. |
| Batch with the policy | “Handle the simple lost-parcel cases”. Show what the policy would resolve in the test run next to what needs you. Open the header badge to show Manual, Test run and Automatic, the euro limit and the undo window. | — |
| Conflict | “Why is FR-10508 different?” Show each source, the model-read findings with confidence, and what staff must verify. | As Yanis, show that no replacement was promised. |
| Replies and claim | “Reply to the customers and file the carrier claim”. Press **Send reply** and **File claim**. | Show the reply in the customer’s case. |

The automated check is `scripts/commerce_copilot_browser.py`. See the
[demo guide](demo-guide.md#the-three-minute-copilot-story).

## More shots (in the Copilot)

These were first written for the earlier staff workspace, which was removed. Each shot is now done in the Copilot: tap
**Investigate FR-…**, **Approve this exact proposal**, **Confirm and create**, the **Approval policy** badge, and the draft
and claim cards. Two things are API calls only: running the sweep on demand and the recovered-amount totals.

| Shot | Staff window | Customer window | Timed check |
| --- | --- | --- | --- |
| Manual resolution | Open Lyon order `FR-10501`. Investigate the report and show the eligibility records. Approve the replacement, then confirm creation in a separate action. | As Camille, open the order in **My orders**, choose **Report a problem**, submit the draft in **Shop support**, and match the case reference. Refresh **My cases** after confirmation. | 12.6 s, compact two-window browser journey |
| Proactive detection | Let the scheduled sweep pick up the prepared carrier loss. When demonstrating the same path on demand, call `POST /api/operations/sweep` and identify the manual trigger in the narration. Show that the new case came from the sweep. | Sign into the new parcel’s fictional customer account. Show the fixed notice received before any customer report. | 2.86 s, combined sweep and claim API fixture |
| Evidence conflict | Open the Saint-Denis conflict. Use **Read carrier note** and the photo evidence control. Show each source, labelled findings, the conflict and which fact staff still need to verify. | Show the conflict owner’s case without internal evidence or policy notes. | 4.9 s, conflict browser journey. Evidence fixtures took 4.31 s and 2.40 s |
| Shadow and automation | Switch **Approval policy** to Test run before investigating low-risk samples. Complete the eligible staff reviews and show the comparable decisions, disagreements and would-be-unsafe count. Switch to Automatic using enough reviewed test-run results (50 by default) or clearly show an audited override on the isolated fictional store. Show the policy’s separate approval, undo window and confirmed outcome on a fresh qualifying case. | Show the notification and eventual new case state for the automatically resolved parcel. | 2.63 s, paired shadow and confirmation API fixture |
| Human selects a resolution | Return to a difficult case. Establish the missing fact, open the eligible resolution choices and explain the selection. Approve that proposal and confirm it separately when supported. Leave genuine conflicts in review. | Show the corresponding customer update. | 2.22 s, exact resolution and authorization API fixture |
| Carrier recovery | Open **Carrier claim** for the verified loss. Review the draft, file it explicitly, show the fictional receipt, and read the recovered amount from `GET /api/operations`. | End on the customer’s resolution without exposing staff or carrier internals. | Included in the 2.86 s sweep and claim fixture |

## Rehearsal record

A clean checkout of `88a818d` reached ready in 79.8 seconds with
`COMMERCE_DEMO_MODE=rules make demo`. Both app routes returned HTTP 200.
The compact browser profile passed 26 checks with two profile skips. The twelve-case
browser profile passed its separate 37.1-second journey. Each browser profile
verified one replacement and reservation in PostgreSQL. Five API fixture checks
passed. API times exclude fixture setup. The evidence checks use supplied
fictional findings and a simulated carrier. They do not measure live carrier or
photo interpretation.

For the recording, keep the wall clock running from each shot’s first action to its visible end state.
Record the raw elapsed times, including worker waits, and note any edit that
compresses a wait. Use the actual browser and local model or OCR configuration
intended for the recording. Save the commit, launch command, health response,
customer and staff page checks, and any route or fixture adjustment. The
simulated clock in the evaluation is a separate measurement.

After the run, stop the isolated stack:

```bash
COMMERCE_DEMO_PROJECT=decisionops-review COMMERCE_DEMO_PORT=18133 bash scripts/demo.sh stop
```

## Recording

The recording is an owner action. Capture both windows at a readable scale
and keep the same order or case reference visible during cuts. Show a field
or saved state that proves each shot’s outcome. Record fictional data only.
Once the recording is available, place the video or GIF link in the README
demo slot. The live demo and status links have their own placeholder.

# Two-window demo and recording shot list

**Run state** · Fresh-checkout run and rehearsal timing pending.

## Setup

Use a fresh checkout and an isolated Docker Compose project with the fictional
store. Start Docker with Compose and set up [local Ollama](LOCAL_MODEL.md).
Choose a free loopback port and use the same project and port for start and stop.

```bash
COMMERCE_DEMO_PROJECT=decisionops-review COMMERCE_DEMO_PORT=18133 make demo
curl --fail --silent --show-error http://127.0.0.1:18133/health
```

Open `/staff` in the staff window and `/customer` in a separate browser profile.
Sign in as the fictional staff account `visitor` and customer `camille` with demo
password `12345`. Confirm that the staff account can open **Approval policy** and
**Operations**. Start in Off mode. Close credential prompts before recording.

Prime the sweep once. Prepare one new verified loss event for an eligible fictional
parcel with no existing case, as described in the [scheduled sweep acceptance
journey](../tests/test_commerce_scheduled_sweep.py). Use isolated fixture data
and note the order number and its customer. Prepare a fictional carrier note and
proof-of-delivery photo for the conflict case. Check that the selected local
evidence provider or OCR can actually read the fixture. The default local text
model by itself does not demonstrate image interpretation. Record the evidence
provider and the fixture preparation alongside the rehearsal.

## Shots

| Shot | Staff window | Customer window | Rehearsed elapsed time |
| --- | --- | --- | --- |
| Manual resolution | Open Lyon order `FR-10501`. Investigate the report and show the eligibility records. Approve the replacement, then confirm creation in a separate action. | As Camille, open the order in **My orders**, choose **Report a problem**, submit the draft in **Shop support**, and match the case reference. Refresh **My cases** after confirmation. | Pending |
| Proactive detection | Let the scheduled sweep pick up the prepared carrier loss. When demonstrating the same path on demand, use **Operations → Run sweep now** and identify the manual trigger in the narration. Show that the new case came from the sweep. | Sign into the new parcel’s fictional customer account. Show the fixed notice received before any customer report. | Pending |
| Evidence conflict | Open the Saint-Denis conflict. Use **Read carrier note** and the photo evidence control. Show each source, labelled findings, the conflict and which fact staff still need to verify. | Show the conflict owner’s case without internal evidence or policy notes. | Pending |
| Shadow and automation | Switch **Approval policy** to Shadow before investigating low-risk samples. Complete the eligible staff reviews and show the comparable decisions, disagreements and would-be-unsafe count. Open On mode using an eligible shadow result or clearly show an audited override on the isolated fictional store. Show the policy’s separate approval, undo window and confirmed outcome on a fresh qualifying case. | Show the notification and eventual new case state for the automatically resolved parcel. | Pending |
| Human selects a resolution | Return to a difficult case. Establish the missing fact, open the eligible resolution choices and explain the selection. Approve that proposal and confirm it separately when supported. Leave genuine conflicts in review. | Show the corresponding customer update. | Pending |
| Carrier recovery | Open **Carrier claim** for the verified loss. Review the draft, file it explicitly, show the fictional receipt, and open **Operations** to display the recovered amount. | End on the customer’s resolution without exposing staff or carrier internals. | Pending |

## Rehearsal record

Keep the wall clock running from each shot’s first action to its visible end state.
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

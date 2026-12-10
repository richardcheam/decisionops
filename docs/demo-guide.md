# Record DecisionOps with live Bedrock models

Use this guide with the fictional Maison Paris shop. Keep one window on
[staff](http://127.0.0.1:8133/copilot) and another browser profile on
[customer](http://127.0.0.1:8133/customer). The default fictional staff username
is `visitor`. The shots name the customer account to use. The default demo
password is `12345`.

## Start a clean recording

Keep your restricted AWS key pair and EU Langfuse keys in the local `.env`.
The Bedrock gateway uses Stockholm and the same four model IDs as the public
release. Model spend across both windows and the worker is capped at $1 per
UTC day for this demo database. Resetting the shop retains the spend records.

Install the [pinned MiniLM files](development.md#repeat-the-development-only-policy-reranker-comparison)
and set `COMMERCE_POLICY_RERANKER_DIR` to that directory in `.env`. Launch
against a separate project if your regular demo has data you want to keep.

```bash
export COMMERCE_DEMO_PROJECT=decisionops-recording COMMERCE_DEMO_PORT=18146
export COMMERCE_DEMO_MODE=bedrock
make demo-scenarios
```

With those settings, open `http://127.0.0.1:18146/copilot` and
`http://127.0.0.1:18146/customer`. `make demo-reset` stops the demo and
restores the original scenarios. Run `make demo-scenarios` again to start
another take. `bash scripts/demo.sh stop` stops the stack and keeps its data.

## The three-minute Copilot story

Staff work happens in one chat at `/copilot`. The agent reads records with
tools and shows the results as cards. Every change waits for a person: approve
the exact proposal, then confirm it separately. Send and File buttons call the
same endpoints as before. The agent cannot press them. The activity panel on
the right shows each step of the current run, the model and the measured
duration and the charged model cost. Costs come from the spend ledger: each
metered Bedrock call records the run and specialist step that made it, never
the prompt. Fixture and rules runs show "no model calls".

Type each line, or press its suggestion chip:

1. **“What needs my attention today?”** The attention card groups the open
   exceptions and names the oldest case. Cases the scheduled sweep found before
   a customer wrote are counted separately.
2. **“Investigate FR-10501”.** The order and shipment specialists read in
   parallel. The activity panel fills in live. The evidence card lists the
   customer, item, verified carrier event, stock and the cited policy clause.
   On the proposal card, press **Approve this exact proposal**, then
   **Confirm and create replacement**. Nothing is created before the second
   press.
3. **“Handle the simple lost-parcel cases”.** These words are an explicit
   command, so the checks start. Without the command, the card offers a
   **Check** button instead. The batch card shows what the approval policy
   would resolve (Shadow) or has resolved (On), next to what needs you. Open
   the policy from the header badge to switch Off, Shadow or On, set the limit
   in euros and the undo window in minutes.
4. **“Why is FR-10508 different?”** The conflict card lists each source,
   the model-read findings with their confidence, and what the person must
   verify. The case stays with staff.
5. **“Reply to the customers and file the carrier claim”.** Replies come from
   fixed templates and appear only where a customer conversation exists. The
   claim appears once a replacement has been created for a verified loss.
   Press **Send reply** and **File claim** yourself.

`scripts/commerce_copilot_browser.py` runs this story in Chromium against a
freshly seeded local stack with fixture specialists, and checks that it
creates exactly one replacement and one claim. Add `--recording` for the
`make demo-scenarios` seed, or `--serve` to keep the stack open.

The classic workspace is frozen at `/staff/classic` and is no longer linked.
The scenarios below describe it.

### Reading Langfuse and costs

Open your EU Langfuse project, select **Tracing**, filter to the recording
time, then match the case ID on the investigation trace. Expand the order and
shipment specialists, their tool reads, and the generations named for the
Bedrock model. Local Bedrock mode samples every trace with those keys
configured. The provider reports token counts. The app prices the tokens using
[its Stockholm catalogue](../config/model_costs.toml), which also defines the
upper bound held before dispatch. A timeout can retain part of the budget
until reviewed. Cloud charges can differ if your rates change.

For a rough scale, 1,000 input tokens and 100 output tokens price at
$0.0000532 with Nova Micro, $0.00072 with Devstral and $0.0026 with Pixtral,
before any extra image tokens. A 1,000-token Titan embedding prices at $0.00002.
The figures use the catalogue rates rather than assuming a fixed number of
calls per shot. Deterministic writes add no model charge by themselves.

## Measured rehearsal

The isolated Compose run finished all six scenarios through the product API.
The [recorded attempts](../results/m14-live-recording.jsonl) include failures
and resumed steps. The [ledger snapshot](../results/m14-live-budget.json)
shows $0.01691 in priced token usage, including setup and diagnostics, and
$0.25907 still held for a request interrupted during debugging. Per-shot
deltas include overlapping worker calls when noted in the checkpoint.

The proof photo initially returned fenced JSON. The decoder now accepts that
wrapper and still validates every finding. The Titan/MiniLM citation was
verified through the app’s policy selector directly. The natural-language
staff prompt in the rehearsal did not select that tool. Devstral was
verified separately through the same metered adapter.

## Classic workspace scenarios

### 1. Lyon, report and replace

- **Customer, Camille.** Open **My orders → FR-10501 → Report a problem** and
  submit the missing-parcel report. Keep its case reference visible.
- **Staff.** Open the same order. Select **Investigate shipment**. When the
  proposal is ready, select **Approve replacement → Confirm approval**. Then
  select **Create replacement → Confirm replacement**.
- **What runs.** Nova Micro routes the customer request and helps the order
  specialist pick payment and compensation reads and the shipment specialist
  pick shipment and carrier reads. The coordinator joins those records with
  the order items, stock and store policy. Application rules verify the exact
  approved proposal before the worker makes the replacement reservation.
- **Show.** In Langfuse, open the matching lost-shipment investigation and its
  Nova generations. The rehearsal’s Lyon trace is `5cd863f3a7f920daaee1a423452c48d0`. Back in Camille’s **My cases**, show the replacement
  created update. The shipment has yet to go out. Budget for the Nova calls.

### 2. Alex, catch a confirmed loss before the customer writes

Stage the carrier update immediately before the shot.

```bash
docker compose --env-file /dev/null -p "$COMMERCE_DEMO_PROJECT" \
  exec -T api python -m decisionops.store.recording_seed --arm-loss
```

- **Staff.** Open **Operations → Run sweep now**, or leave the scheduled sweep
  to pick it up. Open `FR-10522` once the case appears.
- **Customer, Alex.** Open updates and show the fixed message from the shop.
  The customer did not have to file a report.
- **What runs.** The sweep checks verified parcel records and uses a fixed
  notification template. If it queues an investigation, Nova helps the two
  specialists choose evidence reads. In Langfuse, open the new case trace.
  The sweep and template themselves incur no model charge.

### 3. Saint-Denis, check a conflicting delivery record

- **Staff.** Open `FR-10508`. In **Timeline**, expand the events and choose
  **Read carrier note** on the supplied carrier record. In **Visual evidence**
  select **Proof of delivery** and upload [the fictional proof](../data/commerce/evidence-v1/dev-slip-1.png).
  Then choose **Investigate shipment**.
- **Customer, Yanis.** Open the same order’s case. Show that the shop is
  checking the tracking and has not promised a replacement.
- **What runs.** Nova interprets the signed dispatcher note. Tesseract reads
  the printed proof locally. Nova tries to match findings to the OCR lines.
  If that leaves gaps, Pixtral reads the image. A model finding remains marked
  as a model reading. The verified carrier events disagree, so the rules
  keep the case for staff review. Open the carrier-note and visual generations
  around the recording timestamp, then the blocked investigation trace.
  Budget for Nova and potentially one Pixtral call on the proof.

### 4. Compare the approval policy in Shadow mode

- **Staff.** Open **Approval policy**, select **Shadow**, and save. Investigate
  `FR-10503` and `FR-10504`. Approve each exact proposal as the staff member,
  then open **Shadow results** to compare the rule’s recommendation with your
  review. Set an undo window before collecting the Shadow samples. Keep it unchanged
  for On. To show automatic confirmation, choose **On** using the eligible
  shadow results or record the reason for an explicit fictional-demo override.
  Investigate the fresh `FR-10521` and show the undo window before confirmation.
  Return the policy to **Off** afterward.
- **Customer, Camille.** Open `FR-10521` and show its confirmed customer
  update after the undo window.
- **What runs.** Nova helps gather evidence. The versioned policy, enabled by
  a person, decides eligibility for automatic approval, records approval and
  waits before confirming. Open each investigation in Langfuse. Compare the
  policy result and actor in the case and policy screens. Model cost is from
  the investigations, with no inference for approval itself.

### 5. Choose between eligible resolutions

- **Customer, Camille.** Open `FR-10513`. The customer’s report says the
  parcel eventually arrived with a torn tote.
- **Staff.** Upload [the fictional damage photo](../data/commerce/evidence-v1/dev-damage-0.png)
  as **Damage photo**. Under **Resolution options → Verify an item problem**,
  record **Damaged item** after inspecting the evidence. Select **Check
  available options**, review the choices and propose the one you choose.
  Approve and confirm separately. Show the resulting customer update.
- **What runs.** Pixtral reads the image. Store rules decide which choices are
  eligible, then the judgement path asks Nova Micro and can escalate a
  disputed recommendation to Devstral. A person still chooses what to
  propose. In Langfuse, look for the photo generation and resolution judgement
  trace. Budget for Pixtral and the judgement generations that actually ran.
- **Policy lookup.** Ask the staff assistant which store policy applies to
  a low-value item that arrived damaged. When the pinned selector and
  complete Titan index are present, Titan embeds the query and MiniLM ranks
  the scoped policy passages. If either is unavailable, PostgreSQL full-text
  search remains available. Open the citation to verify the wording.

### 6. File a fictional carrier claim

- **Staff.** Return to `FR-10522`, approve its replacement and confirm creation.
  In **Carrier claim**, review the draft and
  click **File claim with fictional carrier**. Show the accepted receipt, then
  open **Operations** to show the recorded recovery.
- **Customer, Alex.** End on the shop’s message. Internal claim amounts and
  recovery records stay on the staff side.
- **What runs.** A deterministic service rechecks the verified carrier loss
  and exact claim draft. The carrier is simulated. This shot requires no
  model call, so open the sweep investigation trace if you want to show the
  previous evidence reads.

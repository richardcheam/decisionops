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
   press. Say in one sentence that there are eight conditions, including **Not
   a repeat claimer**: a customer with two or more compensations in the last 90
   days (limit and window set in the store policy) is never auto-approved and
   goes to a person. The seeded customers have none, so it shows as met.
3. **“Handle the simple lost-parcel cases”.** These words are an explicit
   command, so the checks start. Without the command, the card offers a
   **Check** button instead. The batch card shows what the approval policy
   would resolve (test run) or has resolved (Automatic), next to what needs you. Open
   the policy from the header badge to switch between Manual, Test run and Automatic, set the limit
   in euros and the undo window in minutes.
4. **“Why is FR-10508 different?”** The conflict card lists each source and
   the findings **grouped by source**: the customer’s photo of the delivery
   notice, the carrier’s proof-of-delivery photo and signature, and the
   carrier’s recorded delivery location (a carrier record, not a model
   reading). The vision model only **transcribes** the address it sees; the
   comparison with the order’s delivery address is done in code and shown as
   **code-verified**: the customer’s notice shows 9 rue des Lilas, the same as
   the order, while the carrier’s proof photo shows 17 rue des Bleuets, flagged
   “different from the order address”. The model is never told the order’s
   address. Model-read findings show their confidence; a photo not read yet is
   marked “not read yet”. Any text found inside a photo appears as quoted
   “Text in the photo”, never as an instruction. Staff never upload evidence.
   Press **Ask the customer for a photo** to send one fixed message; the
   customer then adds a photo to their own case. The case stays with staff.
5. **“Reply to the customers and file the carrier claim”.** Replies come from
   fixed templates and appear only where a customer conversation exists. The
   claim appears once a replacement has been created for a verified loss.
   Press **Send reply** and **File claim** yourself. Optional: type "all replies
   look good, can you send them?" (or in French, "tout est bon, tu peux les
   envoyer ?"). The agent says it cannot send them itself and shows the same
   drafts again, with **Send all (N)** and a **Send reply** on each. A draft that
   changed since you saw it is not sent by Send all.

`scripts/commerce_copilot_browser.py` runs this story in Chromium against a
freshly seeded local stack with fixture specialists, and checks that it
creates exactly one replacement and one claim. Add `--recording` for the
`make demo-scenarios` seed, or `--serve` to keep the stack open.

The earlier staff workspace was removed. The scenarios below are done in the Copilot: where they used to name a
screen, they now name the Copilot step. Two things have no screen any more and are API calls: running the sweep on
demand (`POST /api/operations/sweep`) and the recovered-amount totals (`GET /api/operations`). The brake caps and the
reason for an automatic pause are in the **Approval policy** panel.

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

## The plug-in story (M17)

Record these two after the Copilot story, in this order. Both run unattended in the live gate
(`scripts/commerce_agent_stories.py`, spend counted in the same $1 cap).

**From Claude Desktop.** Follow [mcp-clients.md](mcp-clients.md) on the recording stack. The
agent server listens on `COMMERCE_DEMO_MCP_PORT` (default 8766); set the same value when you start
and stop the stack. Issue a key with the investigate scope, then say: "What needs my attention?",
"Investigate FR-10502", "Show me FR-10502 with the approval link". Open the link, press **Approve
this proposal**, then the page's second button, **Confirm and create**. The Copilot story uses FR-10501, so use FR-10502 to
FR-10504 in the same take, or reset the seed between takes.

**From a helpdesk.** Run `.venv/bin/python -B scripts/commerce_agent_stories.py`. It prints each
step as one line and each webhook the receiver gets. Show `proposal.ready` and its
`approval_link`, and the French message that went to `needs_triage` with its deadline.
`--no-browser` approves with two HTTP requests when no browser is available.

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
- **Staff.** In the Copilot, tap **Investigate FR-10501**. When the proposal is
  ready, press **Approve this exact proposal**. Then press **Confirm and create
  replacement** (a separate action).
- **What runs.** Nova Micro routes the customer request and helps the order
  specialist pick payment and compensation reads and the shipment specialist
  pick shipment and carrier reads. The coordinator joins those records with
  the order items, stock and store policy. Application rules verify the exact
  approved proposal before the worker makes the replacement reservation.
- **Optional, Camille attaches a photo.** After the report is understood,
  **Describe a delivery problem**, write what happened and continue. Under
  **Add photos (optional, up to 3)** choose what the photo shows and attach a
  JPEG, PNG or WebP (HEIC is refused with a message; location data is removed).
  Submit the report. The worker reads the photo when the case opens; show it
  in the Copilot evidence list as a **Customer photo**, marked
  model-read with a confidence, or “not read yet” when no vision model is set
  up. Nothing in a photo can approve or create anything.
- **Show.** In Langfuse, open the matching lost-shipment investigation and its
  Nova generations. The rehearsal’s Lyon trace is `5cd863f3a7f920daaee1a423452c48d0`. Back in Camille’s **My cases**, show the replacement
  created update. The shipment has yet to go out. Budget for the Nova calls.

### 2. Alex, catch a confirmed loss before the customer writes

Stage the carrier update immediately before the shot.

```bash
docker compose --env-file /dev/null -p "$COMMERCE_DEMO_PROJECT" \
  exec -T api python -m decisionops.store.recording_seed --arm-loss
```

- **Staff.** Leave the scheduled sweep to pick it up (a manager can run it now
  with `POST /api/operations/sweep`). Ask **What needs my attention today?** and
  open `FR-10522` once the case appears.
- **Customer, Alex.** Open updates and show the fixed message from the shop.
  The customer did not have to file a report.
- **What runs.** The sweep checks verified parcel records and uses a fixed
  notification template. If it queues an investigation, Nova helps the two
  specialists choose evidence reads. In Langfuse, open the new case trace.
  The sweep and template themselves incur no model charge.

### 3. Saint-Denis, check a conflicting delivery record

- **Staff.** Open `FR-10508`. In **Timeline**, expand the events and choose
  **Read carrier note** on the supplied carrier record. **Visual evidence**
  lists the photos by source: the customer’s photo of the delivery notice
  (the seed attaches it as Yanis’s) and the carrier’s proof of delivery with
  its signature, which the worker fetches through the carrier port. Staff
  cannot upload evidence; **Ask the customer for a photo** sends one fixed
  message. Show each photo's source on the evidence card, then ask **Why is FR-10508
  different?**
- **Customer, Yanis.** Open the same order’s case. Show that the shop is
  checking the tracking and has not promised a replacement.
- **What runs.** Nova interprets the signed dispatcher note. Tesseract reads
  the printed proof locally. Nova tries to match findings to the OCR lines.
  If that leaves gaps, Pixtral reads the image. The same worker reads the
  customer’s photo of the notice (a **Photo reading** trace). A model finding
  remains marked as a model reading, with its source; the address check on
  each photo is code, labelled code-verified. The verified carrier
  events disagree, so the rules keep the case for staff review; neither photo
  changes a decision. Open the carrier-note and photo-reading generations
  around the recording timestamp, then the blocked investigation trace.
  Budget for Nova and up to three Pixtral reads (notice, proof, signature).

### 4. Compare the approval policy in a test run

- **Staff.** Open **Approval policy**, select **Test run (no actions)**, and save. The test run is shadow mode: the policy records what it would approve and takes no action. Investigate
  `FR-10503` and `FR-10504`. Approve each exact proposal as the staff member,
  then open **Test run results** to compare the rule’s recommendation with your
  review. Set an undo window before collecting the test-run samples. Keep it unchanged
  for Automatic. To show automatic confirmation, choose **Automatic** once at least 50 test-run
  cases are reviewed with none unsafe (the panel shows "Reviewed N/50 · unsafe 0"), or record the reason
  for an explicit fictional-demo override.
  Investigate the fresh `FR-10521` and show the undo window before confirmation.
  Return the policy to **Manual** afterward. Optional: set **Approvals per day** to 1
  under **Brakes**, investigate a second eligible case, and show that the policy drops
  to **Test run** with a notice and that only a manager can switch it back to Automatic.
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
- **Staff.** The seed gives Camille’s case her photo of the tear under
  **Visual evidence → Customer photos**. Under **Resolution options → Verify
  an item problem**, record **Damaged item** by choosing that photo from the
  list (a typed reference is not accepted). Select **Check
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
  Say **Reply to the customers and file the carrier claim**, review the claim
  card and press **File claim**. Show the accepted receipt; the recovered amount
  is in `GET /api/operations`.
- **Customer, Alex.** End on the shop’s message. Internal claim amounts and
  recovery records stay on the staff side.
- **What runs.** A deterministic service rechecks the verified carrier loss
  and exact claim draft. The carrier is simulated. This shot requires no
  model call, so open the sweep investigation trace if you want to show the
  previous evidence reads.

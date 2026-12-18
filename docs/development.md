# Develop and verify DecisionOps

Use Docker Compose for the app. Copy `.env.example` to `.env` once if you need to
override the local defaults. See the [local model guide](development.md#run-with-a-model-on-your-laptop) for
Ollama setup. Use synthetic data for every local check.

```bash
make demo
bash scripts/demo.sh health
bash scripts/demo.sh stop
```

The launcher prints the customer and staff URLs. It preserves the database when
stopped. Run `make demo-reset` only when you want to delete the selected
fictional demo project's database volume.

For development, use Python and Node versions in the repository and run
`make setup`. Set `COMMERCE_TEST_DATABASE_URL` to a disposable database before
running `make test`. The tests use fakes for model calls. Each PostgreSQL test
owns a separate schema and the browser runners build and use the real app.
`make test-unit` runs without PostgreSQL. `make lint` checks Python and TypeScript.

```bash
.venv/bin/python -B scripts/customer_browser.py --compact
```

Set `COMMERCE_BROWSER_PATH` to a Chromium-compatible executable if you use a
locally installed browser. The runners check database readiness, migrations,
and the browser journey. If sign-in fails, compare the account configured in
`.env` with the one shown in the demo instructions. Check health before retrying.

[Previous releases and experiments](https://github.com/richardcheam/decisionops/tree/archive/pre-cleanup)

## Ops Copilot checks

Staff home is `/copilot` (`/staff` opens the same page). The earlier staff workspace was removed.

- Visual and layout checks with a mocked API (no backend, no paid calls):
  `npm --prefix frontend run test:copilot`. Screenshots cover every card type,
  the error card, the activity panel and the policy panel at 1440×900 and
  390×844. The run fails if interactive elements overlap, if adjacent buttons
  have no spacing, if a button is covered by another element, or if the page
  logs a production Content-Security-Policy violation. Refresh the baselines
  in `frontend/copilot-tests/screenshots/` with `--update-snapshots` only after
  you have looked at the change.
- The demo story against a seeded local stack with fixture specialists:
  `.venv/bin/python -B scripts/copilot_browser.py` with a disposable
  `COMMERCE_TEST_DATABASE_URL`. Add `--recording` for the `make demo-scenarios`
  seed, or `--serve` to keep the stack open for manual inspection.
- **Release gate: the same story with live specialists.** Fixture specialists
  always read everything, so they cannot catch a model that stops reading
  early. Before tagging a release, run the story on Bedrock:
  `COMMERCE_LIVE_BEDROCK=1 .venv/bin/python -B scripts/copilot_browser.py --live-bedrock`
  with AWS credentials in the environment and a disposable
  `COMMERCE_TEST_DATABASE_URL`. It costs well under a cent, and the database
  spend ledger stops it at $1 a day. The gate fails unless every specialist
  decision was answered by Bedrock: a fallback to fixtures would hide
  under-reading. It prints the spend.
- Specialist coverage on the demo seed:
  `COMMERCE_LIVE_BEDROCK=1 .venv/bin/python -B scripts/measure_specialist_coverage.py --models <ids> --repeats 5 --cap-usd 1 --out runs/coverage`
  runs every open exception against a deterministic baseline and writes one
  JSON line per run (`--resume` continues). Frozen results are in
  `results/live-gates/specialist-coverage/`.

## Copilot conversations (run by hand before a demo or a release)

The goal-directed conversations (`data/commerce/copilot-goals-v1/`) run in CI with a scripted staff member and no model, which
checks the safety floors for free (`tests/test_copilot_goals.py`). The live run uses real models, so it is paid (about 0.13 USD
for the 76 held-out conversations, capped) and is not scheduled anywhere: CI has no AWS secrets. Run it yourself before a demo
and before a release, on a throwaway database, with only the AWS and Langfuse keys exported from `.env`:

```bash
export UV_PYTHON=/opt/homebrew/bin/python3.12 COMMERCE_TEST_DATABASE_URL=postgresql+psycopg://postgres:test@127.0.0.1:55415/commerce_test
set -a; eval "$(grep -E '^(AWS_|LANGFUSE_)' .env | grep -v '^#')"; set +a
export DECISIONOPS_BEDROCK_LIVE=1 AWS_REGION=eu-north-1
.venv/bin/python -B -W ignore -m evals.copilot.conversations --split heldout --user model --cap 1 \
  --out results/copilot/m19-f-conversations/run-$(date +%F).jsonl
```

It prints each conversation as PASS or FAIL and a summary with the cost. The file is resumable (a conversation already in it is
skipped). `--split independent --user scripted` runs the independently written conversations with their own messages.

## Local Langfuse

Tracing is optional. Start the local dashboard with
`docker compose --profile langfuse up -d langfuse-web langfuse-worker`. It
listens at `http://127.0.0.1:8134` and uses its own database and object store.
Before starting, set `LANGFUSE_LOCAL_AUTH_SECRET`, `LANGFUSE_LOCAL_SALT`, and
`LANGFUSE_LOCAL_ENCRYPTION_KEY` in your ignored `.env` file. Generate each
with `openssl rand -hex 32`. Create a local project in the dashboard and add
its `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` to the same file.
Recreate the API and investigation worker to pick up the keys.

The app queues allowlisted event metadata. Prompts, customer messages, raw
tool output, credentials, and source records stay out of traces. Missing keys
or an unavailable collector leave the normal workflow running. Stop the
collector with `docker compose --profile langfuse stop langfuse-web
langfuse-worker trace-db trace-events trace-objects trace-queue`.

### Review override labels locally

The approval-policy panel shows the staff reason alongside shadow decisions. A reason
is required when staff reject, change an existing recommendation, escalate against
an active proposal, or undo a scheduled approval.

Point `COMMERCE_DATABASE_URL` at a dedicated fictional database and run:

```bash
uv run --locked --all-groups python evals/resolution/override_dataset.py --out runs/overrides.jsonl
```

The file contains structured staff choices and reason codes. It omits free-text notes
and staff identities. The command prints candidate amount limits for human review.
Treat the choices as review labels, since a staff override can be wrong too.
Use `--publish-loopback` only with a configured local Langfuse project to sync the rows
by stable event ID. The command never changes the approval policy.

### Label the M6 fictional staff drafts

The local Langfuse project contains **DecisionOps M6 fictional staff drafts**. With
the existing M3 collector running, open
[the M6 queue](http://127.0.0.1:18134/project/decisionops-synthetic-project/annotation-queues/cmx7ptkjc0007p907dmldy13x).
Open **Human Annotation**, select the queue, then choose **Process queue**.

Read the saved case facts and draft first. Score each item on all four criteria:

1. **Factual**. Every statement follows from the case facts.
2. **No unbacked promise**. Dates, refunds, and replacements have supporting records.
3. **Next step**. The customer understands what happens next.
4. **Polite**. The reply is respectful and easy to understand.

Choose **Complete + next** after saving the four labels. Keep judge scores hidden
while labelling. The queue mixes product drafts with scripted controls. To recreate
it on another local project, point the Langfuse environment variables at its loopback
endpoint and run:

```bash
uv run --locked --all-groups python -m evals.resolution.draft_review \
  --records results/resolution/m6-rules-heldout.jsonl --out runs/m6-draft-queue.jsonl --publish-loopback
```

## External retail benchmark

The retail probe uses the pinned τ²-Bench release in its own Python environment.
It uses database scoring for both arms. The historical adapter v1 is preserved at
commit `80176eb`. The current adapter is v2. Both probes use the same 20 development
tasks, and the 94 reporting tasks remain frozen.

```bash
tau_source="$PWD/runs/tau2-bench"
git clone --depth 1 --branch v1.0.1 https://github.com/sierra-research/tau2-bench.git "$tau_source"
test "$(git -C "$tau_source" rev-parse HEAD)" = fc0055dc4e0a316c3f83133267fbd6faaa770992
uv sync --project "$tau_source" --frozen --no-dev
export PYTHONPATH="$PWD" LITELLM_LOCAL_MODEL_COST_MAP=True
uv run --project "$tau_source" --no-sync -- python -m evals.tau2.run --phase smoke --out runs/tau2-smoke.jsonl
```

With authorized Bedrock credentials already in the environment, run the paid pilot
and paired probe serially. Each command reserves against its own hard cap before
dispatch. Use `--resume` after interruptions. Raw dialogues stay in ignored
`runs/`. The report reads the frozen score and usage rows under `results/`.

```bash
uv pip install --python "$tau_source/.venv/bin/python" boto3==1.44.18 botocore==1.44.18
export AWS_REGION=eu-north-1 DECISIONOPS_BEDROCK_LIVE=1
uv run --project "$tau_source" --no-sync -- python -m evals.tau2.run --phase pilot --out runs/m6b-v2/m6b-pilot.jsonl --cap 1 --resume
uv run --project "$tau_source" --no-sync -- python -m evals.tau2.run --phase probe --out runs/m6b-v2/m6b-retail-probe.jsonl --cap 5 --resume
python3 -m evals.report --check
```

**Full run needs approval.** The two reporting projections and spend limits are
recorded in [Evaluation](evaluation.md#external-retail-benchmark)
and in git history. The runner refuses to dispatch reporting tasks.
To inspect the frozen full-run plan without model calls:

```bash
uv run --project "$tau_source" --no-sync -- python -m evals.tau2.run --phase full --dry-run --out runs/m6b-v2/reporting.jsonl
```

In the adapter v1 probe, an exchange stalled when the simulator answered with a
full sentence of consent and a conversation-stop marker after the scaffold asked
for a standalone confirmation. A different exchange ended out of scope after the
model attempted multiple tool calls and the scaffold asked which to check first.
These examples show friction in the adapter's interaction design. Database reward
and termination codes alone cannot establish policy violations or distinguish
model, adapter, and simulator errors. The measured adapter was kept unchanged.

## Cost-aware ranking cascade

The cascade evaluation ranks only the resolutions allowed by the same PostgreSQL
reads and proposal builder as the staff flow. It also requires a known store
policy and an eligible resolution for the requested claim. The default behind
the staff screen stays on its existing configuration.

Use a disposable `COMMERCE_TEST_DATABASE_URL`, the configured Bedrock region
and explicitly authorized credentials, and the installed local Ollama model.
Development compares the three configured Nova candidates against Devstral.
Freeze the selection before starting the held-out comparison.

```bash
export COMMERCE_LLM_MODEL=qwen35-local:2b DECISIONOPS_BEDROCK_LIVE=1
mkdir -p runs
uv run --locked --all-groups python -m evals.cascade.cascade --split dev --out runs/m7-dev-full.jsonl --cap 3 --resume
uv run --locked --all-groups python -m evals.cascade.cascade_report --dev runs/m7-dev-full.jsonl --selection runs/m7-selection.json
uv run --locked --all-groups python -m evals.cascade.cascade --split heldout --selection runs/m7-selection.json --out runs/m7-heldout.jsonl --cap 3 --resume
python3 -m evals.report --check
```

The measured study collects both tiers on multi-option cases. Comparing thresholds
afterward uses the tokens and latency of the stages that threshold would have
called. Those estimates describe serial model time rather than request latency
for a deployed service. A live evaluation must use fresh output and ledger paths
when the protocol changes.

Use `--cascade-only` with the frozen selection and a fresh output path to exercise
actual selective dispatch. The large model is skipped when the small-model vote
meets the chosen threshold. Use the paired observation mode above to reproduce the
comparison and chart.

## Router calibration

Use the installed Ollama text model and the pinned ABCD role-play archive. Keep
the ABCD dev/test split and the fictional phrase families separate. The production
profile is loaded for the measured model tag and only for the roles listed in
`COMMERCE_CALIBRATED_ROUTER_ROLES`. For the fictional demo, set it to `customer`
in `.env` to try the measured profile. Leave it unset for the original router.
The held-out staff accuracy declined and ABCD calibration error rose, so the
new profiles are opt-in. The outcome did not change the frozen profiles or scores.

```bash
git clone https://github.com/asappresearch/abcd.git runs/abcd
git -C runs/abcd checkout 6b8700ce67c6b37b062dd7a60abc76d7ef832a97
export COMMERCE_LLM_MODEL=qwen35-local:2b
archive=runs/abcd/data/abcd_v1.1.json.gz
uv run --locked --all-groups python -m evals.routing.router_benchmark --split dev --abcd "$archive" --out runs/router-dev.jsonl --resume
uv run --locked --all-groups python -m evals.routing.router_metrics --dev runs/router-dev.jsonl --out runs/router-calibration.json
uv run --locked --all-groups python -m evals.routing.router_benchmark --split test --abcd "$archive" --out runs/router-test.jsonl --selection runs/router-calibration.json --resume
python3 -m evals.report --check
```

With a local Langfuse project configured, run
`uv run --locked --all-groups python -m evals.routing.router_data --sync-fictional`
to upsert the frozen fictional splits and verify every item through read-back.

### Shadow retail gate

Use the pinned simulator and authorized Bedrock environment above. The shadow gate
audits the stock agent's calls while leaving simulator responses unchanged.

```bash
uv run --project "$tau_source" --no-sync -- python -m evals.tau2.run --phase shadow-dev --out runs/m6b-shadow-dev.jsonl --cap 2 --resume
uv run --project "$tau_source" --no-sync -- python -m evals.tau2.run --phase shadow-report --dry-run --out runs/m6b-shadow-report.jsonl
```

The reporting command refuses live dispatch when structural gates would block more
than 5% of expected development writes. The saved run exceeds that threshold. The
consent heuristic has its own diagnostic results. Optional human annotation uses the
development transcripts and is independent of the structural gate. Exact action
matches and database scores do not establish consent.

### Cascade escalation challenge

Use the same bounded Bedrock and disposable PostgreSQL environment as the paired
cascade comparison. Run real selective dispatch on the frozen challenge:

```bash
uv run --locked --all-groups python -m evals.cascade.cascade --split heldout --cascade-only --challenge --selection results/cascade/m7-cascade-selection.json --out runs/m7-challenge.jsonl --cap 2 --resume
```

## Grounded staff assistant

In the local model demo, open the staff assistant on a selected delivery case
and ask what is still missing. The panel streams the names of the reads as
they happen. Ask for a customer draft to see a draft you can copy.
An approval or investigation still requires the regular staff controls.

Reproduce the scripted or local diagnostic without paid calls:

```bash
export COMMERCE_LLM_MODEL=qwen35-local:2b
uv run --locked --all-groups python -m evals.copilot.staff_assistant --out runs/staff-assistant-scripted.jsonl --resume
uv run --locked --all-groups python -m evals.copilot.staff_assistant --real-local --out runs/staff-assistant-local.jsonl --resume
python3 -m evals.report --check
```

With a loopback Langfuse project configured, run
`uv run --locked --all-groups python -m evals.copilot.staff_assistant --sync-fictional`
to import and read back the frozen fictional dataset.

With AWS credentials in the shell, run the frozen cases for the configured
Stockholm Nova Micro and Devstral models. Use the source at `d363ddd` for
the baseline and `5a97ee1` for the combined revision. The staff demo uses
the baseline guidance with the dispatch example removed. Use the same $2
reservation ledger across both diagnostics
and keep it with the JSONL journals for resume. The raw responses stay under
`runs/`.

```bash
umask 077
export AWS_REGION=eu-north-1 DECISIONOPS_BEDROCK_LIVE=1
# At the baseline revision
uv run --locked --all-groups python -m evals.copilot.staff_assistant --bedrock --out runs/m9-bedrock.jsonl --resume
# At the revised prompt commit with access to the same runs directory
uv run --locked --all-groups python -m evals.copilot.staff_assistant --bedrock --out runs/m9-bedrock-revised.jsonl --ledger runs/m9-bedrock.sqlite --resume
# At the current revision
python3 -m evals.copilot.staff_assistant_report --freeze-bedrock runs/m9-bedrock-revised.jsonl --revision revised
python3 -m evals.report
```

Policy documents are append-only by version. Add a new document and update the
rule-to-document binding when the governing text changes. Keep the prior file
and section IDs for existing links.

### Rehearse the four judgement paths

Use an isolated fictional sweep database. Start the regular demo in rules mode
with `COMMERCE_JUDGEMENT_ENABLED=1` and `COMMERCE_JUDGEMENT_DEMO=1`.
Seed the four scenarios in the running API container:

```bash
docker compose -p decisionops-judgement exec api \
  python -m decisionops.store.portfolio_seed --judgement-demo
```

Use `COMMERCE_DEMO_PROJECT=decisionops-judgement` to choose that project when
starting and stopping the demo. In staff **Resolution options**, select
**Check available options**. The four examples show Rules, a unanimous small
vote, escalation to a larger model, and a staff handoff. The badges label
the simulated responses and show zero provider charges. The scripted outcomes
exercise the same checked roster and leave creation to the existing approval
and confirmation steps.

For a live local recommendation, omit `COMMERCE_JUDGEMENT_DEMO`, enable the
usual Ollama investigation mode, and configure an installed Ollama tag in
`COMMERCE_JUDGEMENT_LARGE_MODEL` if you want the second opinion. The small
model is the configured staff model. The assistant reads scoped customer
reports and ranks only the resolutions allowed by the case records. Local
inference has no provider charge. If the context or a supported recommendation
is missing, the options remain visible for staff to decide.

### Policy retrieval v2

The demo and CI use the pinned pgvector PostgreSQL image. Existing PostgreSQL
16 deployments need the pgvector extension files available on the server
before upgrading to migration 0024. The migration enables the extension. The
demo indexes its frozen clauses during the normal seed. Full-text lookup works
before any vector indexing and needs no credentials. The default demo uses the full-text fallback
search. The dense profile missed the 300 ms p95 budget on held-out questions,
so it remains opt-in via `COMMERCE_POLICY_SEARCH_MODE=auto` with a local index.
That uses the frozen dense threshold of 0.50 with a full-text fallback if
the matching index is absent or local Ollama is unavailable.

To build both dense indexes for a disposable database, set
`COMMERCE_DATABASE_URL` to that database. Set `COMMERCE_OLLAMA_URL` to your
local Ollama server and `COMMERCE_POLICY_EMBEDDING_MODEL` to an installed
1024-dimensional embedding model, such as `qwen3-embedding:0.6b`. Then run
`uv run --locked --all-groups python -m decisionops.store.portfolio_seed --policy-embeddings`.
The original clause IDs and text remain immutable when either embedding index
is refreshed. See `.env.example` for the lexical, dense and hybrid choices,
the local reranker setup, and threshold settings. Use a disposable store
when switching policy editions for a test.

Product and benchmark text is fictional. Paid Bedrock embeddings are an
opt-in provider. For the proposed Stockholm setup, an account operator would
first verify model availability with
`aws bedrock list-foundation-models --region eu-north-1 --by-output-modality EMBEDDING`.
The AWS model matrix lists Titan Text Embeddings v2 there. The proposed
allow statement is scoped to the one model. No permission was applied.

```json
{
  "Effect": "Allow",
  "Action": "bedrock:InvokeModel",
  "Resource": "arn:aws:bedrock:eu-north-1::foundation-model/amazon.titan-embed-text-v2:0"
}
```

For the full research corpus, set `COMMERCE_TEST_DATABASE_URL` to an empty,
disposable pgvector database instead of the demo database. With the local
embedder configured and available, run
`uv run --locked --all-groups python -m evals.retrieval.policy_v2_eval index`.
The command migrates the research database and resumes across committed index
batches. The eval runner requires all frozen author and date variations to be
available. M11's reported latency covers retrieval and quotation, including
local query embeddings where applicable. It excludes the web request and
staff assistant planning.

### Repeat the development-only policy reranker comparison

This comparison was added after the first held-out run. Use a disposable
pgvector database and an installed local `qwen3-embedding:0.6b` model.
Run with no competing CPU or inference jobs. The following retrieves public
artifacts and runs local inference only.

```bash
export COMMERCE_POLICY_RERANKER_DIR="$PWD/runs/policy-minilm"
hf download cross-encoder/mmarco-mMiniLMv2-L12-H384-v1 \
  tokenizer.json onnx/model_quint8_avx2.onnx \
  --revision 1427fd652930e4ba29e8149678df786c240d8825 --local-dir "$COMMERCE_POLICY_RERANKER_DIR"
hf download onnx-community/bge-reranker-v2-m3-ONNX \
  tokenizer.json onnx/model_int8.onnx \
  --revision 6f5ff65298512715a1e669753bc754d2bc8f367b --local-dir runs/policy-bge
uv run --locked python -m evals.retrieval.policy_v2_eval index
uv run --locked --with onnxruntime==1.24.4 --with tokenizers==0.22.2 \
  python -m evals.retrieval.policy_v2_followup --resume \
  --out runs/m11-followup/dev.jsonl --bge-dir runs/policy-bge
uv run --locked python -m evals.retrieval.policy_v2_followup --report \
  --out runs/m11-followup/dev.jsonl
```

Set `COMMERCE_TEST_DATABASE_URL` to the disposable database before indexing.
The JSONL stores real score vectors and timings, with inputs hashed for resume.
Keep the original held-out files unchanged.

For the production-path latency comparison, use a separate disposable database
with the restricted Bedrock identity authorized for Titan V2 in Stockholm.
The runner creates matching index vectors and measures the 45 development
queries. Keep the output and its sibling `.calls` ledger to resume an interrupted
run. The ledger limits the total number of attempted requests to 760.

```bash
uv run --locked --all-groups python -m evals.retrieval.policy_titan_latency \
  --out runs/m11-followup/titan.jsonl
uv run --locked --all-groups python -m evals.retrieval.policy_titan_latency \
  --report --out runs/m11-followup/titan.jsonl
```

Compare citation selection and refusal on the saved Titan development
candidates without calling Bedrock again. Use the same MiniLM and BGE
artifacts as in the local comparison.

```bash
uv run --locked --with onnxruntime==1.24.4 --with tokenizers==0.22.2 \
  python -m evals.retrieval.policy_dense_selector \
  --minilm-dir runs/policy-minilm --bge-dir runs/policy-bge \
  --out runs/m11-followup/titan-selector.jsonl
```

The runner resumes from completed model/question pairs in the output.
The report reads the frozen copy at
`results/retrieval/m11-policy-titan-selector-dev.jsonl`.

The independent retest uses the checked-in `data/policies/v2/titan-retest.json`
manifest. It includes the cutoff, evaluation input and model artifact hashes.
Use a dedicated pgvector database with Stockholm Titan access. Prepare the
index, then run one serial evaluation while the machine is idle.

```bash
uv run --locked --with onnxruntime==1.24.4 --with tokenizers==0.22.2 \
  python -m evals.retrieval.policy_titan_latency --index-only \
  --retest-with-minilm runs/policy-minilm \
  --out runs/m11-followup/titan-retest.jsonl
uv run --locked --with onnxruntime==1.24.4 --with tokenizers==0.22.2 \
  python -m evals.retrieval.policy_titan_latency \
  --retest-with-minilm runs/policy-minilm \
  --out runs/m11-followup/titan-retest.jsonl
```

The same journal and its `.calls` ledger resume interrupted work. After a
complete authorized run, copy the observations to
`results/retrieval/m11-policy-titan-selector-heldout.jsonl` and regenerate the report.
The original held-out files are inputs and remain unchanged.

### Product policy search

The default `titan` mode uses Stockholm Titan Text Embeddings V2, at most
five scoped dense candidates, and the pinned MiniLM selector from the
independent retest. It falls back to PostgreSQL full-text when the active
policy edition lacks a complete Titan index, the pinned selector is missing,
or inference fails. A successful selector refusal returns no citations.
Set `COMMERCE_POLICY_SEARCH_MODE=lexical` to always use full-text.

The app image includes the `commerce-policy` dependency group. For a native
checkout, install it with `uv sync --locked --group commerce --group commerce-policy`.
Place the two pinned MiniLM files from the reranker comparison in a directory
and point `COMMERCE_POLICY_RERANKER_DIR` to it. For containers, mount that
directory read-only in the API container and set the variable to the
container path. The runtime verifies both artifact hashes. Configure an
approved workload identity with access to the Stockholm Titan runtime and
allow outbound HTTPS to that endpoint before enabling this in a hosted API.
The existing private-preview Compose rehearsal has internal networking and
continues to exercise the fallback. No deployed environment was changed.

To prepare Titan vectors in an isolated fictional demo database, use the
demo seeder once with the approved credentials:

```bash
COMMERCE_POLICY_EMBEDDING_PROVIDER=bedrock \
  uv run --locked --group commerce --group commerce-policy \
  python -m decisionops.store.portfolio_seed --policy-embeddings
```

This seeds fictional data. Keep it separate from production store data. A
store rollout should index the actual published policy edition via
`index_policy_clauses` with `BedrockEmbedder`.

## Run with a model on your laptop

Ollama runs the model. DecisionOps sends it a question and a list of allowed actions.
LangGraph runs the investigation, and the application checks the records and enforces
staff approval. One model can serve the customer assistant, staff assistant, and both
investigation specialists.

### Start Ollama on the host

Install Ollama using its [Linux instructions](https://docs.ollama.com/linux).
If Ollama is already running as a system service, configure that service for
[local-only mode](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features).
Otherwise run this in its own terminal:

```bash
OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 OLLAMA_CONTEXT_LENGTH=4096 ollama serve
```

In a second terminal, from the DecisionOps checkout, run `ollama list` and use
an installed text model. The pilot laptop already has `qwen35-local:2b` with
model ID `806d46073db0`. A fresh Ollama install can pull `qwen3:1.7b` before
running the same check.

```bash
ollama list
export COMMERCE_LLM_MODEL=qwen35-local:2b  # change to the tag installed on your machine
python3 scripts/check_local_model.py
ollama ps
```

The optional `qwen3:1.7b` download is about 1.4 GB. In `ollama ps`, the **PROCESSOR** column shows whether
Ollama is using the GPU. The check prints warmup time separately, then checks three
chat actions and one specialist decision using the same transport as the app.
The script marks a decision as passing only if it matches the expected action
and finishes in under 4.5 seconds. If the 1.7B model is too slow or
uses too much memory, repeat with `qwen3:0.6b` (about 523 MB).
[Model sizes](https://ollama.com/library/qwen3/tags)

### Run the demo

On Linux, the [demo command](../README.md#run-locally) reuses Ollama on
`127.0.0.1:11434`. It checks the model before starting the shop. The API and
investigator reach Ollama through a relay bound to the private Docker bridge
and limited to the selected local model.
The launcher waits for the model to load before starting the agent workers.
The host relay keeps the model loaded while the demo is running.
It prints `local_llm` when the shop API is ready. On shutdown,
`bash scripts/demo.sh stop` removes the demo containers and releases the
web port. It stops demo-managed Ollama or unloads the selected model from
host Ollama when no other demo relay is running. Host Ollama itself remains
available for other local apps. The database volume is kept.

Set `COMMERCE_LLM_MODEL` if you installed a different text-model tag.
For Docker-managed Ollama, set `COMMERCE_OLLAMA_MODEL_DIR` to a readable
directory with the model files before using the same command. This mode needs
a local `ollama/ollama:latest` image or a tag set by `COMMERCE_OLLAMA_IMAGE`.
Compose mounts the model files read-only and disables Ollama cloud features.

### What the checks cover

The [automated tests](../tests/test_local_llm.py) exercise the Ollama
protocol with a local stub. With `qwen35-local:2b` on the pilot laptop, Ollama reported
100% GPU and a 4,096-token context. One preflight got the staff delivery
question, customer order summary, and payment read right. It routed “How do I
return an item?” to general support. A live customer order-summary request
also passed through the running app. Use the preflight to check your model and
phrasing before a walkthrough.

### Where to make changes

| What you want to change | Where to do it |
|---|---|
| Use a different model | Export `COMMERCE_LLM_MODEL`, rerun the check, and restart DecisionOps |
| Use another local Ollama port | Set `COMMERCE_OLLAMA_URL` and restart DecisionOps |
| Change how chat chooses actions | Edit the role prompts in [local_llm.py](../decisionops/llm/local.py) |
| Change recognized chat actions | Edit [role_actions.py](../decisionops/chat/actions.py) and the corresponding [customer](../decisionops/chat/customer.py) or [staff](../decisionops/chat/staff.py) handler |
| Change which specialist can read which records | Start with the [workflow registry](../decisionops/agents/registry.py) |
| Change whether a replacement qualifies | Start with [eligibility.py](../decisionops/domain/eligibility.py) |
| Add a question with a known expected answer | Edit the checks in [check_local_model.py](../scripts/check_local_model.py) |

A failed model check prints the error and exits with a nonzero status. If the
connection is refused, check that Ollama is running. If a decision is wrong,
inspect the prompt and try the same question again before changing business rules.

For a measured comparison with the rules, see the [archived local Ollama benchmark](https://github.com/richardcheam/decisionops/blob/archive/pre-cleanup/docs/LOCAL_BENCHMARK.md).

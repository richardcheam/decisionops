# Run DecisionOps with a model on your laptop

Ollama runs the model. DecisionOps sends it a question and a list of allowed actions.
LangGraph runs the investigation, and the application checks the records and enforces
staff approval. One model can serve the customer assistant, staff assistant, and both
investigation specialists.

## Start Ollama on the host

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

## Run the demo

On Linux, the [demo command](../README.md#run-the-demo) reuses Ollama on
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

## What the checks cover

The [automated tests](../tests/test_commerce_local_llm.py) exercise the Ollama
protocol with a local stub. With `qwen35-local:2b` on the pilot laptop, Ollama reported
100% GPU and a 4,096-token context. One preflight got the staff delivery
question, customer order summary, and payment read right. It routed “How do I
return an item?” to general support. A live customer order-summary request
also passed through the running app. Use the preflight to check your model and
phrasing before a walkthrough. [Benchmark results](LOCAL_BENCHMARK.md)

## Where to make changes

| What you want to change | Where to do it |
|---|---|
| Use a different model | Export `COMMERCE_LLM_MODEL`, rerun the check, and restart DecisionOps |
| Use another local Ollama port | Set `COMMERCE_OLLAMA_URL` and restart DecisionOps |
| Change how chat chooses actions | Edit the role prompts in [local_llm.py](../decisionops/commerce/local_llm.py) |
| Change recognized chat actions | Edit [role_actions.py](../decisionops/commerce/role_actions.py) and the corresponding [customer](../decisionops/commerce/customer.py) or [staff](../decisionops/commerce/conversations.py) handler |
| Change which specialist can read which records | Start with the [workflow registry](../decisionops/commerce/workflow_registry.py) |
| Change whether a replacement qualifies | Start with [eligibility.py](../decisionops/commerce/eligibility.py) |
| Add a question with a known expected answer | Edit the checks in [check_local_model.py](../scripts/check_local_model.py) |

A failed model check prints the error and exits with a nonzero status. If the
connection is refused, check that Ollama is running. If a decision is wrong,
inspect the prompt and try the same question again before changing business rules.

For a measured comparison with the rules, see the [local Ollama benchmark](LOCAL_BENCHMARK.md).

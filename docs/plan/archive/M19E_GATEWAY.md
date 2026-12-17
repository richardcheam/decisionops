# M19-E · Provider-agnostic model gateway (after Part D, not before)

Goal: switching provider or model for any role is one line of config. All safety limits stay identical for every provider.

1. **Config.** Per-role selection, for example `[roles] copilot_reply = "bedrock:eu.amazon.nova-micro-v1:0"`, with `copilot_router`,
   `specialists`, `vision` and `judge` the same way. `[providers.bedrock|mistral|openai_compatible]` hold `endpoint`, `region`,
   `api_key_env` (the variable's name only) and a `data_location` note ("EU residency, US provider", "EU provider", "SecNumCloud").
   The current `[selection]` keys keep working: they map onto roles.
2. **One gateway for all providers.** The same spend reservation and ledger, max-token bound, allowlist (a role may only use models
   listed in config with a price), timeouts, retries, tracing (provider, model and region on every Langfuse generation) and
   structured output (forced tool use where the provider supports it, strict JSON parse otherwise).
3. **Providers.** Bedrock (existing); the Mistral API on the EU regional endpoint (`api.eu.mistral.ai`); an OpenAI-compatible
   adapter (covers OVHcloud AI Endpoints, Scaleway, vLLM and other self-hosted servers). No new provider in production without the
   owner's key.
4. **Presets** documented: `aws-eu` (default), `mistral-eu`, `sovereign`. `/status.json` shows the active provider and data
   location per role.
5. **Tests with fake providers only** (no paid calls): the same budget, limit and refusal behaviour per provider; an unknown model
   or provider fails closed at startup.
6. **Eval hook.** The Part C harness (`evals/copilot_models.py`) can run any role on any configured provider, so a switch is
   "change one line, run the eval".

Owner-only: creating the Mistral API key (with a spending limit), adding it to the server environment, and any Terraform or IAM
change. Reuse: `decisionops/llm/public_bedrock.py` (`MeteredClient`, `forced_tool`, throttle retries) and
`decisionops/llm/model.py` (`ChatModel._request_json`, the strict parser) become the gateway's core; the Part C run in
`results/m19-c-models/` is the baseline to compare any new provider against.

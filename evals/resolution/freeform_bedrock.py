"""The free-form agent control on a capable model: Devstral through Bedrock, with the same read tools and policy text.

A ReAct loop where the model picks which read tools to call and then names one action. It is a recommendation only: nothing
here can write. Every model call is metered against the run's spend ledger before dispatch (the same reserve-then-settle rule
as the evidence model), so the run cannot pass its cap.
"""

from contextlib import contextmanager
import os

from langchain_core.callbacks import BaseCallbackHandler

from decisionops.llm.spend import charge_nanos

INPUT_BOUND = 12_000  # a ReAct turn here holds the policy, one report and a few small tool results
OUTPUT_BOUND = 384


class Meter(BaseCallbackHandler):
    """Reserve before each model call, settle on the usage the provider reports."""

    raise_error = True

    def __init__(self, spend, catalog, model, call_id):
        self.spend, self.catalog, self.model, self.call_id = spend, catalog, model, call_id
        self.calls = 0
        self.costs = {"input": 0, "output": 0}
        self.tokens = {"input_tokens": 0, "output_tokens": 0}

    def _key(self, run_id):
        return f"{self.call_id}:{run_id}"

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self.spend.reserve(
            self._key(run_id), charge_nanos(self.catalog, self.model, INPUT_BOUND, OUTPUT_BOUND)
        )
        self.calls += 1

    def on_llm_end(self, response, *, run_id, **kwargs):
        message = response.generations[0][0].message
        usage = getattr(message, "usage_metadata", None) or {}
        costs = charge_nanos(
            self.catalog, self.model, usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        )
        self.spend.settle(self._key(run_id), costs)
        for part, amount in costs.items():
            self.costs[part] += amount
        for field in self.tokens:
            self.tokens[field] += usage.get(field, 0)


class BedrockFreeform:
    """What `ablation.recommend` needs from a model: a name and a chat context."""

    def __init__(self, model, catalog, spend, call_id, *, transport=None):
        self.model = model
        self.catalog = catalog
        self.meter = Meter(spend, catalog, model, call_id)
        self._transport = transport
        self.latest_usage = None
        self.latest_cost = None

    @contextmanager
    def _chat(self, **_ignored):
        yield self._transport or self._live()
        self.latest_usage = dict(self.meter.tokens) if self.meter.calls else None
        self.latest_cost = dict(self.meter.costs) if self.meter.calls else None

    def _live(self):
        if os.environ.get("DECISIONOPS_BEDROCK_LIVE") != "1":
            raise ValueError("Enable DECISIONOPS_BEDROCK_LIVE for explicit paid evaluation")
        if os.environ.get("AWS_REGION") != self.catalog["region"]:
            raise ValueError("AWS_REGION must match the priced Bedrock catalog")
        from botocore.config import Config
        from langchain_aws import ChatBedrockConverse

        return ChatBedrockConverse(
            model=self.model,
            region_name=self.catalog["region"],
            max_tokens=OUTPUT_BOUND,
            temperature=0,
            disable_streaming=True,
            callbacks=[self.meter],
            config=Config(
                retries={"total_max_attempts": 5, "mode": "adaptive"},
                connect_timeout=5,
                read_timeout=60,
            ),
        )

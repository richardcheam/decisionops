"""Opt-in Bedrock Converse transport for bounded evidence evaluation runs."""

import base64
import json
import os
import time

from decisionops.llm.model import reject_non_json_number, unique_keys
from decisionops.llm.spend import charge_nanos


class BedrockEvidenceModel:
    def _emit(self, event, **fields):
        # A model call is traced only inside a named turn, never as a root of its own.
        from decisionops.agents.observability import current_turn

        turn = current_turn()
        if turn is not None:
            _, trace_id = turn
            self.tracer.emit(trace_id, event, attempt=1, **fields)

    def __init__(
        self,
        model,
        catalog,
        spend,
        call_id,
        *,
        transport=None,
        tracer=None,
        capture_raw=False,
        temperature=0,
    ):
        self.model = model
        self.catalog = catalog
        self.spend = spend
        self.call_id = call_id
        self.tracer = tracer
        self.input_limit = catalog["models"][model]["max_input_tokens"]
        self.output_limit = 512
        self.latest_usage = None
        self.latest_cost = None
        self.capture_raw = capture_raw
        self.raw_text = None
        self.stop_reason = None
        self.attempted = False
        if transport is None:
            if os.environ.get("DECISIONOPS_BEDROCK_LIVE") != "1":
                raise ValueError("Enable DECISIONOPS_BEDROCK_LIVE for explicit paid evaluation")
            if os.environ.get("AWS_REGION") != catalog["region"]:
                raise ValueError("AWS_REGION must match the priced Bedrock catalog")
            from botocore.config import Config
            from langchain_aws import ChatBedrockConverse

            transport = ChatBedrockConverse(
                model=model,
                region_name=catalog["region"],
                max_tokens=self.output_limit,
                temperature=temperature,
                disable_streaming=True,
                config=Config(
                    retries={"total_max_attempts": 1, "mode": "standard"},
                    connect_timeout=5,
                    read_timeout=35,
                ),
            )
        self.transport = transport

    def extract_json(self, instruction, features, schema):
        return self._extract(instruction, features, schema)

    def extract_image_json(self, instruction, features, png, schema):
        return self._extract(instruction, features, schema, png)

    def _extract(self, instruction, features, schema, png=None):
        from langchain_core.messages import HumanMessage

        prompt = (
            instruction
            + "\nReturn only a JSON object matching this schema.\n"
            + json.dumps(schema, ensure_ascii=False)
            + "\nEvidence data:\n"
            + json.dumps(features, ensure_ascii=False)
        )
        content = [{"type": "text", "text": prompt}]
        if png is not None:
            if not isinstance(png, bytes) or len(png) > 2_000_000:
                raise ValueError("Provide bounded PNG evidence")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": "data:"
                        + ("image/jpeg" if png[:3] == b"\xff\xd8\xff" else "image/png")
                        + ";base64,"
                        + base64.b64encode(png).decode("ascii")
                    },
                }
            )
        maximum = charge_nanos(self.catalog, self.model, self.input_limit, self.output_limit)
        self.spend.reserve(self.call_id, maximum)
        started = time.monotonic()
        if self.tracer is not None:
            self._emit(
                "model",
                model=self.model,
                span_id=self.call_id,
                phase="start",
                input={"prompt": prompt, "image_bytes": len(png) if png is not None else 0},
            )
        status, output = "failed", {"reason": "response_unavailable"}
        try:
            self.attempted = True
            response = self.transport.invoke([HumanMessage(content=content)])
            text = response.text
            if self.capture_raw:
                self.raw_text = text
                self.stop_reason = (getattr(response, "response_metadata", None) or {}).get(
                    "stopReason"
                )
            usage = response.usage_metadata or {}
            input_tokens, output_tokens = usage.get("input_tokens"), usage.get("output_tokens")
            costs = charge_nanos(self.catalog, self.model, input_tokens, output_tokens)
            self.latest_usage = {"input_tokens": input_tokens, "output_tokens": output_tokens}
            self.latest_cost = costs
            self.spend.settle(self.call_id, costs)
            if len(text) > 32_000:
                raise ValueError("Model reply exceeded the evidence response limit")
            raw = text.strip()
            if raw.startswith("```json\n") and raw.endswith("```"):
                raw = raw[8:-3].strip()
            output = json.loads(
                raw, object_pairs_hook=unique_keys, parse_constant=reject_non_json_number
            )
            if not isinstance(output, dict):
                raise ValueError("Model did not return an evidence JSON object")
            status = "success"
            return output
        finally:
            if self.tracer is not None:
                self._emit(
                    "model",
                    model=self.model,
                    span_id=self.call_id,
                    phase="end",
                    latency_ms=round((time.monotonic() - started) * 1000),
                    status=status,
                    output=output,
                    cost_nanos=self.latest_cost,
                    **(self.latest_usage or {}),
                )

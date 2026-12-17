"""One guarded Bedrock transport shared by the public demo's model roles."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import json
import os
from pathlib import Path
from time import sleep

from decisionops.llm.model import ChatModel
from decisionops.llm.public_budget import PublicModelBudget
from decisionops.llm.spend import charge_nanos, model_catalog


def public_demo():
    return os.environ.get("COMMERCE_PUBLIC_DEMO") == "1"


def public_models():
    return public_demo() and os.environ.get("COMMERCE_PUBLIC_BEDROCK") == "1"


def local_bedrock():
    return not public_demo() and os.environ.get("COMMERCE_STAFF_INVESTIGATION_MODE") == "bedrock"


def metered_bedrock():
    return public_models() or local_bedrock()


@lru_cache(maxsize=1)
def catalog():
    return model_catalog(Path(__file__).resolve().parents[2] / "config/model_costs.toml")


@lru_cache(maxsize=1)
def control_engine():
    from decisionops.store.database import database_engine

    key = "COMMERCE_DATABASE_URL" if local_bedrock() else "COMMERCE_SANDBOX_DATABASE_URL"
    return database_engine(os.environ[key])


@lru_cache(maxsize=1)
def budget():
    return PublicModelBudget(
        control_engine(),
        "1" if local_bedrock() else os.environ.get("COMMERCE_PUBLIC_DAILY_USD", "0.50"),
        "31" if local_bedrock() else os.environ.get("COMMERCE_PUBLIC_MONTHLY_USD", "5"),
        monthly_max=31 if local_bedrock() else 10,
    )


@lru_cache(maxsize=8)
def runtime_client(timeout):
    import boto3
    from botocore.config import Config

    return boto3.Session(region_name=catalog()["region"]).client(
        "bedrock-runtime",
        config=Config(
            connect_timeout=min(1, timeout),
            read_timeout=timeout,
            retries={"mode": "standard", "total_max_attempts": 1},
        ),
    )


ATTRIBUTION = ContextVar("model_spend_attribution", default=None)


@contextmanager
def attributed(run_id, step):
    """Charge the metered calls made inside this block to one investigation step.

    Set it in the thread that calls the model: context does not follow new threads.
    """
    token = ATTRIBUTION.set({"run_id": run_id, "step": step})
    try:
        yield
    finally:
        ATTRIBUTION.reset(token)


THROTTLE_BACKOFF = (0.4, 1.2)  # seconds before each of at most two retries of a throttled call
TOOL_NAMES = {"decisionops_extraction"}


def forced_tool(config):
    """True only for one tool with an object schema, which the model is forced to call."""
    if not isinstance(config, dict) or set(config) != {"tools", "toolChoice"}:
        return False
    tools = config["tools"]
    if not isinstance(tools, list) or len(tools) != 1 or set(tools[0]) != {"toolSpec"}:
        return False
    spec = tools[0]["toolSpec"]
    if not isinstance(spec, dict) or set(spec) - {"name", "description", "inputSchema"}:
        return False
    name = spec.get("name")
    schema = spec.get("inputSchema")
    return (
        name in TOOL_NAMES
        and isinstance(schema, dict)
        and set(schema) == {"json"}
        and config["toolChoice"] == {"tool": {"name": name}}
    )


class MeteredClient:
    """Expose only the two operations used by these adapters."""

    def __init__(self, client, ledger, prices):
        self.client = client
        self.ledger = ledger
        self.prices = prices
        self.retries = (
            0  # throttled calls that were tried again (counted apart from the calls themselves)
        )
        self.failure = (
            None  # why the last call failed: throttling, timeout, access, validation or other
        )
        self.failure_code = None  # the provider's error code (or exception name) for that failure

    def _attempt(self, invoke):
        from botocore.exceptions import ClientError

        for delay in (*THROTTLE_BACKOFF, None):
            try:
                return invoke()
            except ClientError as error:
                code = error.response.get("Error", {}).get("Code")
                if code != "ThrottlingException" or delay is None:
                    raise
                self.retries += 1
                sleep(delay)

    def _invoke(self, model, maximum_output, invoke, usage):
        from botocore.exceptions import (
            BotoCoreError,
            ClientError,
            ConnectTimeoutError,
            ReadTimeoutError,
        )
        from sqlalchemy.exc import SQLAlchemyError

        maximum_input = self.prices["models"][model]["max_input_tokens"]
        maximum = sum(charge_nanos(self.prices, model, maximum_input, maximum_output).values())
        try:
            reservation = self.ledger.reserve(
                maximum, attribution={**(ATTRIBUTION.get() or {}), "model": model}
            )
        except SQLAlchemyError:
            raise ValueError("Public model budget unavailable") from None
        self.failure = self.failure_code = None
        try:
            result = self._attempt(invoke)
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            self.failure = {
                "ThrottlingException": "throttling",
                "AccessDeniedException": "access",
                "ValidationException": "validation",
            }.get(code, "other")
            self.failure_code = code
            if error.response.get("Error", {}).get("Code") in {
                "AccessDeniedException",
                "ResourceNotFoundException",
                "ThrottlingException",
                "ValidationException",
            }:
                try:
                    self.ledger.settle(reservation, 0, available=False)
                except SQLAlchemyError:
                    pass
            else:
                self._unavailable(reservation)
            raise ValueError("Bedrock unavailable") from None
        except (BotoCoreError, OSError, ValueError) as error:
            self.failure = (
                "timeout"
                if isinstance(error, (TimeoutError, ConnectTimeoutError, ReadTimeoutError))
                or "timed out" in str(error).lower()
                else "other"
            )
            self.failure_code = type(error).__name__
            self._unavailable(reservation)
            raise ValueError("Bedrock unavailable") from None
        try:
            input_tokens, output_tokens = usage(result)
            actual = sum(charge_nanos(self.prices, model, input_tokens, output_tokens).values())
            self.ledger.settle(reservation, actual)
        except (SQLAlchemyError, TypeError, KeyError, ValueError):
            self._unavailable(reservation)
            raise ValueError("Bedrock usage could not be verified") from None
        return result

    def _unavailable(self, reservation):
        from sqlalchemy.exc import SQLAlchemyError

        try:
            self.ledger.unavailable(reservation)
        except SQLAlchemyError:
            pass

    def converse(self, *, modelId, inferenceConfig, **request):
        selection = self.prices["selection"]
        if modelId not in {selection[k] for k in ("default_small", "large", "vision")}:
            raise ValueError("Unapproved public model")
        maximum = inferenceConfig["maxTokens"]
        if type(maximum) is not int or not 1 <= maximum <= 512:
            raise ValueError("Unbounded public output")
        if (
            set(request) - {"messages", "system", "additionalModelRequestFields", "toolConfig"}
            or request.get("additionalModelRequestFields")
            or ("toolConfig" in request and not forced_tool(request["toolConfig"]))
        ):
            raise ValueError("Unsupported public inference options")
        return self._invoke(
            modelId,
            maximum,
            lambda: self.client.converse(
                modelId=modelId, inferenceConfig=inferenceConfig, **request
            ),
            lambda result: (result["usage"]["inputTokens"], result["usage"]["outputTokens"]),
        )

    def embed(self, query):
        model = self.prices["selection"]["embedding"]

        def invoke():
            response = self.client.invoke_model(
                modelId=model,
                contentType="application/json",
                accept="application/json",
                body=json.dumps({"inputText": query, "dimensions": 1024, "normalize": True}),
            )
            with response["body"] as body:
                data = body.read(65537)
            if len(data) > 65536:
                raise ValueError("Oversized embedding")
            return json.loads(data)

        return self._invoke(model, 0, invoke, lambda result: (result["inputTextTokenCount"], 0))[
            "embedding"
        ]


class PublicBedrockModel(ChatModel):
    provider = "bedrock"

    def __init__(self, role="default_small", *, gateway=None):
        self.model = catalog()["selection"][role]
        self.temperature = 0
        self.gateway = gateway

    @contextmanager
    def _chat(self, *, timeout, max_tokens, **_):
        from botocore.exceptions import BotoCoreError
        from langchain_aws import ChatBedrockConverse

        gateway = None
        try:
            gateway = self.gateway or MeteredClient(
                runtime_client(round(max(0.1, timeout), 1)), budget(), catalog()
            )
            yield ChatBedrockConverse(
                client=gateway,
                bedrock_client=gateway,
                region_name=catalog()["region"],
                model=self.model,
                max_tokens=max_tokens,
                temperature=self.temperature,
                disable_streaming=True,
                cache=False,
            )
        except (BotoCoreError, OSError, KeyError):
            raise ValueError("Public Bedrock runtime unavailable") from None
        finally:
            # A call that ends in "Bedrock unavailable" says nothing about why. Keep the provider's code (throttling,
            # timeout, access, ...) so a log line can name it. Never the request or the reply.
            if gateway is not None and getattr(gateway, "failure", None):
                self.last_failure = (gateway.failure, gateway.failure_code)
            else:
                self.last_failure = None

    def _trace(self):
        from decisionops.agents.observability import model_trace_config

        return model_trace_config(model=self.model)

    def extract_json(self, instruction, features, schema, *, config=None, **limits):
        return super().extract_json(
            instruction, features, schema, config=config or self._trace(), **limits
        )

    def extract_image_json(self, instruction, features, png, schema, *, config=None):
        return super().extract_image_json(
            instruction, features, png, schema, config=config or self._trace()
        )

    def introduction(self, *, config=None):
        with self._chat(timeout=4, max_tokens=24) as chat:
            reply = chat.invoke(
                [("human", "Write one brief, friendly shop greeting. Make no promises.")],
                config=config,
            )
        if not self._finished(reply) or not 0 < len(reply.text) <= 240:
            raise ValueError("Model greeting was incomplete")
        yield reply.text


class PublicBedrockEmbedder:
    @property
    def model_id(self):
        return f"bedrock:{catalog()['selection']['embedding']}"

    def embed_query(self, query):
        if not metered_bedrock():
            raise ValueError("Public Bedrock is disabled")
        from botocore.exceptions import BotoCoreError

        try:
            return MeteredClient(runtime_client(3), budget(), catalog()).embed(query)
        except (BotoCoreError, OSError, KeyError):
            raise ValueError("Public Bedrock runtime unavailable") from None

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

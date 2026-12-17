"""One guarded Mistral transport (the EU regional endpoint) with the same limits as the Bedrock one.

``MeteredMistralTransport`` plays the part of ``public_bedrock.MeteredClient``: it checks the request against an
allowlist, reserves the worst-case charge in the shared ledger before anything is sent, and settles from the
provider's own usage figures. A definite refusal settles at zero. An uncertain failure keeps its reservation.
"""

from contextlib import contextmanager
from math import ceil
import json
from time import sleep
from urllib.parse import urlsplit

import httpx

from decisionops.llm.model import (
    JSON_RESPONSE_BYTES,
    BoundedTransport,
    ChatModel,
    ResponseLimitError,
)
from decisionops.llm.public_bedrock import ATTRIBUTION, THROTTLE_BACKOFF, budget, catalog
from decisionops.llm.spend import SpendLimit, charge_nanos

# What the provider SDK may put in a request. No tools, no streaming, no provider-side options.
REQUEST_KEYS = {
    "model",
    "messages",
    "max_tokens",
    "temperature",
    "top_p",
    "stream",
    "response_format",
    "safe_prompt",
}
CHAT_PATH = "/chat/completions"
DEFINITE_REFUSALS = {
    400: "validation",
    401: "access",
    403: "access",
    404: "validation",
    422: "validation",
    429: "throttling",
}


class MistralUnavailable(ValueError):
    """The metered call failed. The message is fixed and never quotes the provider."""


class MeteredMistralTransport(httpx.BaseTransport):
    def __init__(self, inner, ledger, prices, profile):
        self.inner = inner
        self.ledger = ledger
        self.prices = prices
        self.profile = profile
        self.allowed = set(profile.selection.values())
        self.retries = 0  # throttled calls tried again, counted apart from the calls themselves
        self.failure = None  # throttling, timeout, access, validation or other
        self.failure_code = None  # the HTTP status or the exception name

    def close(self):
        self.inner.close()

    def _checked(self, request):
        base = urlsplit(self.profile.endpoint)
        if (
            request.method != "POST"
            or request.url.scheme != "https"
            or request.url.host != base.hostname
            or request.url.path != base.path.rstrip("/") + CHAT_PATH
            or request.url.query
        ):
            raise MistralUnavailable("Unapproved public model endpoint")
        try:
            body = json.loads(request.content)
        except ValueError:
            raise MistralUnavailable("Unsupported public inference options") from None
        if not isinstance(body, dict) or set(body) - REQUEST_KEYS or body.get("stream"):
            raise MistralUnavailable("Unsupported public inference options")
        if body.get("model") not in self.allowed:
            raise MistralUnavailable("Unapproved public model")
        maximum = body.get("max_tokens")
        if type(maximum) is not int or not 1 <= maximum <= 512:
            raise MistralUnavailable("Unbounded public output")
        return body["model"], maximum

    def _unavailable(self, reservation):
        from sqlalchemy.exc import SQLAlchemyError

        try:
            self.ledger.unavailable(reservation)
        except SQLAlchemyError:
            pass

    def _refused(self, reservation, status):
        from sqlalchemy.exc import SQLAlchemyError

        self.failure = DEFINITE_REFUSALS[status]
        self.failure_code = str(status)
        try:
            self.ledger.settle(reservation, 0, available=False)
        except SQLAlchemyError:
            pass

    def handle_request(self, request):
        from sqlalchemy.exc import SQLAlchemyError

        model, maximum_output = self._checked(request)
        maximum_input = self.prices["models"][model]["max_input_tokens"]
        maximum = sum(charge_nanos(self.prices, model, maximum_input, maximum_output).values())
        try:
            reservation = self.ledger.reserve(
                maximum, attribution={**(ATTRIBUTION.get() or {}), "model": model}
            )
        except SQLAlchemyError:
            raise MistralUnavailable("Public model budget unavailable") from None
        self.failure = self.failure_code = None
        try:
            for delay in (*THROTTLE_BACKOFF, None):
                response = self.inner.handle_request(request)
                response.read()
                if response.status_code != 429 or delay is None:
                    break
                response.close()
                self.retries += 1
                sleep(delay)
        except (httpx.HTTPError, OSError, ValueError, ResponseLimitError) as error:
            timed_out = isinstance(error, (TimeoutError, httpx.TimeoutException)) or (
                "timed out" in str(error).lower()
            )
            self.failure = "timeout" if timed_out else "other"
            self.failure_code = type(error).__name__
            self._unavailable(reservation)
            raise MistralUnavailable("Mistral unavailable") from None
        if response.status_code in DEFINITE_REFUSALS:
            self._refused(reservation, response.status_code)
            raise MistralUnavailable("Mistral unavailable")
        if response.status_code != 200:
            self.failure, self.failure_code = "other", str(response.status_code)
            self._unavailable(reservation)
            raise MistralUnavailable("Mistral unavailable")
        try:
            usage = response.json()["usage"]
            actual = sum(
                charge_nanos(
                    self.prices, model, usage["prompt_tokens"], usage["completion_tokens"]
                ).values()
            )
            self.ledger.settle(reservation, actual)
        except (SQLAlchemyError, TypeError, KeyError, ValueError):
            self._unavailable(reservation)
            raise MistralUnavailable("Mistral usage could not be verified") from None
        return response


class PublicMistralModel(ChatModel):
    provider = "mistral"
    visual = True  # the vision roles of this profile read photos

    def __init__(self, role="default_small", *, profile, transport=None, ledger=None, prices=None):
        self.profile = profile
        self.transport = transport
        self.ledger = ledger
        self.prices = prices
        super().__init__(profile.selection[role], profile.endpoint, provider="mistral")

    @contextmanager
    def _chat(self, *, timeout, max_tokens, limit=JSON_RESPONSE_BYTES, **_):
        meter = None
        try:
            inner = self.transport or BoundedTransport(limit, timeout, local=False)
            meter = MeteredMistralTransport(
                inner, self.ledger or budget(), self.prices or catalog(), self.profile
            )
            with httpx.Client(
                base_url=self.endpoint,
                headers={"Authorization": f"Bearer {self._api_key}"},
                transport=meter,
                timeout=timeout,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                yield self._provider_model(
                    model=self.model,
                    endpoint=self.endpoint,
                    api_key=self._api_key,
                    client=client,
                    max_tokens=max_tokens,
                    max_retries=0,
                    temperature=self.temperature,
                    timeout=ceil(timeout),
                )
        except (SpendLimit, MistralUnavailable, ResponseLimitError, TimeoutError):
            raise
        except Exception:
            raise ValueError("Public Mistral runtime unavailable") from None
        finally:
            # Say why a call failed (throttling, timeout, access, ...) without the request or the reply.
            self.last_failure = (
                (meter.failure, meter.failure_code) if meter is not None and meter.failure else None
            )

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

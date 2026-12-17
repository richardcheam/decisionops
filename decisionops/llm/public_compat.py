"""One guarded OpenAI-compatible transport for every non-Bedrock profile (Mistral's EU endpoint, a local vLLM or Ollama).

``MeteredCompatTransport`` plays the part of ``public_bedrock.MeteredClient``: it checks each request against an
allowlist, reserves the worst-case charge in the shared ledger before anything is sent, and settles from the
provider's own usage figures. A definite refusal settles at zero. An uncertain failure keeps its reservation.
The wire format is the OpenAI chat-completions one, so the same adapter serves any host a profile names.
"""

from contextlib import contextmanager
import json
from time import sleep
from urllib.parse import urlsplit

import httpx

from decisionops.llm.model import ChatModel, ResponseLimitError
from decisionops.llm.public_bedrock import ATTRIBUTION, THROTTLE_BACKOFF, budget, catalog
from decisionops.llm.spend import SpendLimit, charge_nanos

# What the provider SDK may put in a request. No tools, no streaming, no provider-side options.
REQUEST_KEYS = {
    "model",
    "messages",
    "max_tokens",
    "max_completion_tokens",
    "temperature",
    "top_p",
    "stream",
    "response_format",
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


class CompatUnavailable(ValueError):
    """The metered call failed. The message is fixed and never quotes the provider."""


class MeteredCompatTransport(httpx.BaseTransport):
    def __init__(self, inner, ledger, prices, profile):
        self.inner = inner
        self.ledger = ledger
        self.prices = prices
        self.profile = profile
        self.allowed = set(profile.selection.values())
        self.retries = 0  # throttled calls tried again, counted apart from the calls themselves
        self.failure = None  # throttling, timeout, access, validation or other
        self.failure_code = None  # the HTTP status or the exception name
        self.spend_limited = False  # the shared ledger refused the reservation

    def close(self):
        self.inner.close()

    def _checked(self, request):
        base = urlsplit(self.profile.endpoint)
        if (
            request.method != "POST"
            or request.url.scheme != base.scheme
            or request.url.host != base.hostname
            or request.url.port != base.port
            or request.url.path != base.path.rstrip("/") + CHAT_PATH
            or request.url.query
        ):
            raise CompatUnavailable("Unapproved public model endpoint")
        try:
            body = json.loads(request.content)
        except ValueError:
            raise CompatUnavailable("Unsupported public inference options") from None
        if not isinstance(body, dict) or set(body) - REQUEST_KEYS or body.get("stream"):
            raise CompatUnavailable("Unsupported public inference options")
        if body.get("model") not in self.allowed:
            raise CompatUnavailable("Unapproved public model")
        bounds = [body[key] for key in ("max_tokens", "max_completion_tokens") if key in body]
        if not bounds or any(type(bound) is not int or not 1 <= bound <= 512 for bound in bounds):
            raise CompatUnavailable("Unbounded public output")
        return body["model"], max(bounds)

    def _charges(self, model, prompt, completion):
        """Nanodollars for a call. A profile with no prices (a local server) costs nothing but is still counted."""
        if not self.profile.priced:
            return 0
        return sum(charge_nanos(self.prices, model, prompt, completion).values())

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
        maximum_input = (
            self.prices["models"][model]["max_input_tokens"] if self.profile.priced else 0
        )
        # The ledger needs a positive reservation, so a free local call holds one nanodollar.
        maximum = max(self._charges(model, maximum_input, maximum_output), 1)
        try:
            reservation = self.ledger.reserve(
                maximum, attribution={**(ATTRIBUTION.get() or {}), "model": model}
            )
        except SpendLimit:
            self.spend_limited = True
            raise
        except SQLAlchemyError:
            raise CompatUnavailable("Public model budget unavailable") from None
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
            raise CompatUnavailable("Model provider unavailable") from None
        if response.status_code in DEFINITE_REFUSALS:
            self._refused(reservation, response.status_code)
            raise CompatUnavailable("Model provider unavailable")
        if response.status_code != 200:
            self.failure, self.failure_code = "other", str(response.status_code)
            self._unavailable(reservation)
            raise CompatUnavailable("Model provider unavailable")
        try:
            usage = response.json()["usage"]
            actual = self._charges(model, usage["prompt_tokens"], usage["completion_tokens"])
            self.ledger.settle(reservation, actual)
        except (SQLAlchemyError, TypeError, KeyError, ValueError):
            self._unavailable(reservation)
            raise CompatUnavailable("Model provider usage could not be verified") from None
        return response


class PublicCompatModel(ChatModel):
    """The OpenAI-compatible model of a profile. The SDK is ChatOpenAI on the chat-completions API."""

    visual = True  # the vision roles of a profile read photos

    def __init__(self, role="default_small", *, profile, transport=None, ledger=None, prices=None):
        self.profile = profile
        self.role = role
        self.transport = transport
        self.ledger = ledger
        self.prices = prices
        self._meter = None
        self.local_transport = profile.name == "local"
        super().__init__(
            profile.selection[role],
            profile.endpoint,
            provider="openai",
            api_key_env=profile.api_key_env or "",
        )

    def _metered(self, inner):
        self._meter = MeteredCompatTransport(
            self.transport or inner,
            self.ledger or budget(),
            self.prices or catalog(),
            self.profile,
        )
        return self._meter

    @contextmanager
    def _chat(self, **options):
        self._meter = None
        try:
            try:
                with super()._chat(**options) as chat:
                    yield chat
            except ValueError:
                # The SDK wraps whatever the transport raised, so say it was the spend limit when it was.
                if self._meter is not None and self._meter.spend_limited:
                    raise SpendLimit("Public model budget unavailable") from None
                raise
        finally:
            # Say why a call failed (throttling, timeout, access, ...) without the request or the reply.
            meter = self._meter
            self.last_failure = (
                (meter.failure, meter.failure_code) if meter and meter.failure else None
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
        with self._chat(timeout=4, limit=65536, max_tokens=24) as chat:
            reply = chat.invoke(
                [("human", "Write one brief, friendly shop greeting. Make no promises.")],
                config=config,
            )
        if not self._finished(reply) or not 0 < len(reply.text) <= 240:
            raise ValueError("Model greeting was incomplete")
        yield reply.text

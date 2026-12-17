"""Deployment profiles: one setting picks the provider, and every provider runs under the same meter.

No paid or remote calls: Bedrock is a boto3-style fake, the EU endpoint an httpx mock transport, and the local
profile talks to a real OpenAI-compatible server that this file starts on 127.0.0.1.
"""

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import httpx
import pytest

from decisionops.llm import profiles
from decisionops.llm.public_bedrock import MeteredClient, PublicBedrockModel, catalog
from decisionops.llm.public_compat import (
    CompatUnavailable,
    MeteredCompatTransport,
    PublicCompatModel,
)
from decisionops.llm.spend import SpendLimit, charge_nanos

EU = "https://api.eu.mistral.ai/v1"
LOCAL = "http://127.0.0.1:11434/v1"
SCHEMA = {
    "type": "object",
    "properties": {"kind": {"type": "string"}},
    "required": ["kind"],
    "additionalProperties": False,
}


@pytest.fixture(autouse=True)
def fake_env(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "test-key-not-real")
    for name in (
        "DECISIONOPS_PROFILE",
        "MISTRAL_BASE_URL",
        "DECISIONOPS_LOCAL_BASE_URL",
        "COMMERCE_LLM_MODEL",
        "COMMERCE_LOCAL_VISION_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("decisionops.llm.public_bedrock.sleep", lambda _: None)
    monkeypatch.setattr("decisionops.llm.public_compat.sleep", lambda _: None)


class Ledger:
    def __init__(self, cap=None):
        self.reserved, self.settled, self.unavailable_calls, self.cap = [], [], [], cap

    def reserve(self, maximum, attribution=None):
        if self.cap is not None and sum(self.reserved) + maximum > self.cap:
            raise SpendLimit("test cap")
        self.reserved.append(maximum)
        self.attribution = attribution
        return len(self.reserved)

    def settle(self, reservation, actual, *, available=True):
        self.settled.append((reservation, actual, available))

    def unavailable(self, reservation):
        self.unavailable_calls.append(reservation)


# --- the providers behind one small interface -------------------------------------------------------


class BedrockSide:
    name = "aws"

    def __init__(self, ledger, behaviour):
        self.profile = profiles.load("aws")
        self.dispatched = 0

        def converse(**kwargs):
            self.dispatched += 1
            return behaviour.bedrock(kwargs)

        self.meter = MeteredClient(SimpleNamespace(converse=converse), ledger, catalog())

    def call(self, model, max_tokens):
        return self.meter.converse(modelId=model, inferenceConfig={"maxTokens": max_tokens})


class CompatSide:
    base = EU
    name = "eu-cloud"

    def __init__(self, ledger, behaviour):
        self.profile = profiles.load(self.name)
        self.dispatched = 0

        def handler(request):
            self.dispatched += 1
            return behaviour.compat(request)

        self.meter = MeteredCompatTransport(
            httpx.MockTransport(handler), ledger, catalog(), self.profile
        )
        self.client = httpx.Client(base_url=self.base, transport=self.meter)

    def call(self, model, max_tokens):
        reply = self.client.post(
            "/chat/completions",
            json={"model": model, "messages": [], "max_tokens": max_tokens},
        )
        return reply.json()


class LocalSide(CompatSide):
    base = LOCAL
    name = "local"


class Behaviour:
    """What the fake provider does. Subclassed per scenario so every side behaves alike."""

    usage = (100, 10)

    def bedrock(self, _):
        return {
            "output": {"message": {"role": "assistant", "content": [{"text": "{}"}]}},
            "stopReason": "end_turn",
            "usage": {"inputTokens": self.usage[0], "outputTokens": self.usage[1]},
        }

    def compat(self, _):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "{}"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": self.usage[0], "completion_tokens": self.usage[1]},
            },
        )


class Timeout(Behaviour):
    def bedrock(self, _):
        from botocore.exceptions import ReadTimeoutError

        raise ReadTimeoutError(endpoint_url="https://synthetic.invalid")

    def compat(self, request):
        raise httpx.ReadTimeout("timed out", request=request)


class Throttled(Behaviour):
    def bedrock(self, _):
        from botocore.exceptions import ClientError

        raise ClientError({"Error": {"Code": "ThrottlingException"}}, "Converse")

    def compat(self, _):
        return httpx.Response(429, json={"message": "slow down"})


class ServerError(Behaviour):
    def bedrock(self, _):
        from botocore.exceptions import ClientError

        raise ClientError({"Error": {"Code": "InternalServerException"}}, "Converse")

    def compat(self, _):
        return httpx.Response(503, text="unavailable")


SIDES = [BedrockSide, CompatSide, LocalSide]


def role(side, name="default_small"):
    return side.profile.selection[name]


def cost(side, model, prompt, completion):
    """What the ledger should hold: the price table, or one nanodollar for a free local call."""
    if not side.profile.priced:
        return 0
    return sum(charge_nanos(catalog(), model, prompt, completion).values())


# --- the same limits for every provider -------------------------------------------------------------


@pytest.mark.parametrize("Side", SIDES)
def test_reserve_before_dispatch_and_settle_from_the_providers_own_usage(Side):
    ledger = Ledger()
    side = Side(ledger, Behaviour())
    model = role(side)
    side.call(model, 48)
    if side.profile.priced:
        maximum_input = catalog()["models"][model]["max_input_tokens"]
        assert ledger.reserved == [cost(side, model, maximum_input, 48)]
    else:
        assert ledger.reserved == [1]  # the ledger wants a positive reservation
    assert ledger.settled == [(1, cost(side, model, 100, 10), True)]
    assert side.dispatched == 1


@pytest.mark.parametrize("Side", SIDES)
def test_an_exhausted_cap_never_dispatches(Side):
    ledger = Ledger(cap=0)
    side = Side(ledger, Behaviour())
    with pytest.raises(SpendLimit):
        side.call(role(side), 48)
    assert side.dispatched == 0 and ledger.settled == []


@pytest.mark.parametrize("Side", SIDES)
def test_a_model_outside_the_roles_is_refused_before_anything_is_reserved(Side):
    ledger = Ledger()
    side = Side(ledger, Behaviour())
    with pytest.raises(ValueError, match="Unapproved"):
        side.call("some-other-model", 48)
    assert side.dispatched == 0 and ledger.reserved == []


@pytest.mark.parametrize("Side", SIDES)
@pytest.mark.parametrize("bound", [0, 513, 10_000, "48", True, None])
def test_output_is_bounded_before_dispatch(Side, bound):
    ledger = Ledger()
    side = Side(ledger, Behaviour())
    with pytest.raises((ValueError, TypeError)):
        side.call(role(side), bound)
    assert side.dispatched == 0 and ledger.reserved == []


@pytest.mark.parametrize("Side", SIDES)
def test_a_timeout_keeps_its_reservation_and_names_the_cause(Side):
    ledger = Ledger()
    side = Side(ledger, Timeout())
    with pytest.raises(ValueError, match="unavailable"):
        side.call(role(side), 48)
    assert ledger.settled == [] and ledger.unavailable_calls == [1]
    assert side.meter.failure == "timeout"


@pytest.mark.parametrize("Side", SIDES)
def test_an_unexpected_server_error_keeps_its_reservation(Side):
    ledger = Ledger()
    side = Side(ledger, ServerError())
    with pytest.raises(ValueError, match="unavailable"):
        side.call(role(side), 48)
    assert ledger.settled == [] and ledger.unavailable_calls == [1]
    assert side.meter.failure == "other"


@pytest.mark.parametrize("Side", SIDES)
def test_throttling_is_retried_twice_then_settled_at_zero(Side):
    ledger = Ledger()
    side = Side(ledger, Throttled())
    with pytest.raises(ValueError, match="unavailable"):
        side.call(role(side), 48)
    assert side.dispatched == 3 and side.meter.retries == 2
    assert ledger.settled == [(1, 0, False)] and side.meter.failure == "throttling"


# --- the OpenAI-compatible adapter in particular ----------------------------------------------------


def request(url=f"{EU}/chat/completions", **changes):
    body = {"model": "ministral-3b-latest", "messages": [], "max_tokens": 48}
    body.update(changes)
    # A key set to Ellipsis is removed, so a test can send a request with no bound at all.
    return httpx.Request("POST", url, json={k: v for k, v in body.items() if v is not ...})


def meter_for(name="eu-cloud", **kwargs):
    called, ledger = [], Ledger()
    meter = MeteredCompatTransport(
        httpx.MockTransport(lambda r: called.append(r) or Behaviour().compat(r)),
        ledger,
        catalog(),
        profiles.load(name),
    )
    return meter, called, ledger


@pytest.mark.parametrize(
    "bad",
    [
        {"tools": [{"type": "function"}]},
        {"tool_choice": "any"},
        {"stream": True},
        {"n": 4},
        {"model": "mistral-large-latest"},
        {"max_tokens": ..., "max_completion_tokens": 9999},
        {"max_tokens": ...},
        {"max_tokens": None},
    ],
)
def test_the_allowlist_refuses_options_models_and_streaming(bad):
    meter, called, ledger = meter_for()
    with pytest.raises(CompatUnavailable):
        meter.handle_request(request(**bad))
    assert called == [] and ledger.reserved == []


def test_either_spelling_of_the_output_bound_is_accepted_and_both_are_checked():
    meter, called, _ = meter_for()
    meter.handle_request(request(max_tokens=..., max_completion_tokens=64))
    assert len(called) == 1
    with pytest.raises(CompatUnavailable):
        meter.handle_request(request(max_tokens=64, max_completion_tokens=600))


@pytest.mark.parametrize(
    "url",
    [
        "https://api.mistral.ai/v1/chat/completions",  # the global endpoint: no commitment about location
        "https://api.us.mistral.ai/v1/chat/completions",
        "http://api.eu.mistral.ai/v1/chat/completions",
        "https://api.eu.mistral.ai:8443/v1/chat/completions",
        "https://api.eu.mistral.ai/v1/embeddings",
        "https://api.eu.mistral.ai/v1/chat/completions?x=1",
        "https://example.com/v1/chat/completions",
    ],
)
def test_the_meter_calls_only_the_profiles_chat_endpoint(url):
    meter, called, ledger = meter_for()
    with pytest.raises(CompatUnavailable):
        meter.handle_request(request(url))
    assert called == [] and ledger.reserved == []


def test_a_local_profile_may_not_call_a_hosted_endpoint():
    meter, called, ledger = meter_for("local")
    with pytest.raises(CompatUnavailable):
        meter.handle_request(
            request(f"{EU}/chat/completions", model=role(SimpleNamespace(profile=meter.profile)))
        )
    assert called == [] and ledger.reserved == []


def test_a_definite_refusal_settles_at_zero_with_the_status_as_the_code():
    ledger = Ledger()
    side = CompatSide(ledger, SimpleNamespace(compat=lambda r: httpx.Response(401, json={})))
    with pytest.raises(ValueError):
        side.call(role(side), 48)
    assert ledger.settled == [(1, 0, False)]
    assert (side.meter.failure, side.meter.failure_code) == ("access", "401")


def test_a_reply_without_usage_is_not_trusted_and_keeps_its_reservation():
    ledger = Ledger()
    side = CompatSide(ledger, SimpleNamespace(compat=lambda r: httpx.Response(200, json={})))
    with pytest.raises(CompatUnavailable, match="usage"):
        side.call(role(side), 48)
    assert ledger.settled == [] and ledger.unavailable_calls == [1]


def completion(content, prompt=50, answer=5):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": prompt, "completion_tokens": answer},
        },
    )


def test_the_model_reads_json_through_the_meter_and_the_key_stays_in_the_header():
    seen = []

    def handler(req):
        seen.append(req)
        return completion('{"kind": "status"}')

    ledger = Ledger()
    model = PublicCompatModel(
        "default_small",
        profile=profiles.load("eu-cloud"),
        transport=httpx.MockTransport(handler),
        ledger=ledger,
        prices=catalog(),
    )
    assert model.extract_json("Classify.", {"text": "where is my parcel"}, SCHEMA) == {
        "kind": "status"
    }
    (sent,) = seen
    assert sent.url.host == "api.eu.mistral.ai" and sent.url.path == "/v1/chat/completions"
    assert sent.headers["authorization"] == "Bearer test-key-not-real"
    assert b"test-key-not-real" not in sent.content
    body = json.loads(sent.content)
    assert body["model"] == "ministral-3b-latest" and "tools" not in body
    assert body["response_format"]["json_schema"]["strict"] is True
    assert ledger.settled == [
        (1, sum(charge_nanos(catalog(), "ministral-3b-latest", 50, 5).values()), True)
    ]


def test_an_exhausted_cap_reaches_the_caller_as_a_spend_limit_through_the_sdk():
    model = PublicCompatModel(
        "default_small",
        profile=profiles.load("eu-cloud"),
        transport=httpx.MockTransport(lambda r: pytest.fail("dispatched")),
        ledger=Ledger(cap=0),
        prices=catalog(),
    )
    with pytest.raises(SpendLimit):
        model.extract_json("Classify.", {"text": "x"}, SCHEMA)


def test_a_photo_is_read_by_the_vision_role_through_the_same_meter():
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return completion('{"address_text": "9 rue des Lilas"}', 900, 20)

    ledger = Ledger()
    model = PublicCompatModel(
        "vision",
        profile=profiles.load("eu-cloud"),
        transport=httpx.MockTransport(handler),
        ledger=ledger,
        prices=catalog(),
    )
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    schema = {
        "type": "object",
        "properties": {"address_text": {"type": "string"}},
        "additionalProperties": False,
    }
    assert model.extract_image_json("Transcribe.", {}, png, schema) == {
        "address_text": "9 rue des Lilas"
    }
    assert seen[0]["model"] == "ministral-8b-latest"
    assert base64.b64encode(png).decode() in json.dumps(seen[0]["messages"])
    assert len(ledger.settled) == 1


# --- the local profile against a real OpenAI-compatible server ---------------------------------------


class FakeServer:
    """A tiny OpenAI-compatible server on 127.0.0.1, standing in for vLLM or Ollama."""

    def __init__(self, reply):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("content-length", 0))
                outer.requests.append(
                    {
                        "path": self.path,
                        "headers": dict(self.headers),
                        "body": json.loads(self.rfile.read(length)),
                    }
                )
                payload = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def local_server(monkeypatch):
    server = FakeServer(
        {
            "id": "x",
            "object": "chat.completion",
            "model": "qwen-test",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": '{"kind": "status"}'},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
        }
    )
    monkeypatch.setenv("DECISIONOPS_PROFILE", "local")
    monkeypatch.setenv("DECISIONOPS_LOCAL_BASE_URL", server.url)
    monkeypatch.setenv("COMMERCE_LLM_MODEL", "qwen-test")
    yield server
    server.close()


def test_the_local_profile_reads_json_from_an_openai_compatible_server(local_server):
    ledger = Ledger()
    model = PublicCompatModel("large", profile=profiles.active(), ledger=ledger, prices=catalog())
    assert model.extract_json("Classify.", {"text": "where is my parcel"}, SCHEMA) == {
        "kind": "status"
    }
    (seen,) = local_server.requests
    assert seen["path"] == "/v1/chat/completions" and seen["body"]["model"] == "qwen-test"
    assert seen["body"]["response_format"]["json_schema"]["strict"] is True
    assert "tools" not in seen["body"] and not seen["body"].get("stream")
    # A local server never receives a credential, not even the SDK's placeholder.
    assert "authorization" not in {key.lower() for key in seen["headers"]}
    assert ledger.reserved == [1] and ledger.settled == [(1, 0, True)]


def test_the_local_profile_still_bounds_and_allowlists(local_server):
    model = PublicCompatModel("large", profile=profiles.active(), ledger=Ledger(), prices=catalog())
    other = PublicCompatModel("large", profile=profiles.active(), ledger=Ledger(), prices=catalog())
    other.model = "an-uninstalled-model"
    with pytest.raises(ValueError):
        other.extract_json("Classify.", {"text": "x"}, SCHEMA)
    assert local_server.requests == []
    assert model.extract_json("Classify.", {"text": "x"}, SCHEMA) == {"kind": "status"}
    body = local_server.requests[0]["body"]
    assert 1 <= (body.get("max_tokens") or body.get("max_completion_tokens")) <= 512


def test_an_exhausted_cap_stops_a_local_call_too(local_server):
    model = PublicCompatModel(
        "large", profile=profiles.active(), ledger=Ledger(cap=0), prices=catalog()
    )
    with pytest.raises(SpendLimit):
        model.extract_json("Classify.", {"text": "x"}, SCHEMA)
    assert local_server.requests == []


# --- choosing and validating a profile --------------------------------------------------------------


def test_aws_is_the_default_and_selects_bedrock_models():
    assert profiles.active().name == "aws"
    model = profiles.role_model("large")
    assert isinstance(model, PublicBedrockModel) and model.model == catalog()["selection"]["large"]


def test_eu_cloud_selects_the_eu_endpoint_whatever_the_environment_says(monkeypatch):
    monkeypatch.setenv("DECISIONOPS_PROFILE", "eu-cloud")
    monkeypatch.setenv("MISTRAL_BASE_URL", "https://api.mistral.ai/v1")  # the global endpoint
    for name in profiles.ROLES:
        model = profiles.role_model(name)
        assert isinstance(model, PublicCompatModel)
        assert model.endpoint == EU and model.model == profiles.active().selection[name]


def test_local_takes_its_models_and_address_from_the_environment(monkeypatch):
    monkeypatch.setenv("DECISIONOPS_PROFILE", "local")
    profile = profiles.active()
    assert profile.endpoint == LOCAL and profile.priced is False
    assert profile.selection == {"default_small": "qwen35-local:2b", "large": "qwen35-local:2b"}
    assert not profiles.has_role("vision")
    with pytest.raises(ValueError, match="no model for vision"):
        profiles.role_model("vision")
    monkeypatch.setenv("COMMERCE_LLM_MODEL", "llama-3")
    monkeypatch.setenv("COMMERCE_LOCAL_VISION_MODEL", "llava")
    monkeypatch.setenv("DECISIONOPS_LOCAL_BASE_URL", "http://127.0.0.1:8000/v1")  # vLLM
    profile = profiles.active()
    assert profile.endpoint == "http://127.0.0.1:8000/v1"
    assert profile.selection["large"] == "llama-3" and profile.selection["vision"] == "llava"
    assert profiles.has_role("vision_fallback")


def test_the_local_profile_refuses_a_remote_address(monkeypatch):
    monkeypatch.setenv("DECISIONOPS_PROFILE", "local")
    for url in (
        "https://api.openai.com/v1",
        "http://192.168.1.20:8000/v1",
        "http://example.com/v1",
    ):
        monkeypatch.setenv("DECISIONOPS_LOCAL_BASE_URL", url)
        with pytest.raises(ValueError, match="approved"):
            profiles.active()


def test_every_priced_role_of_every_profile_has_a_model_and_a_price():
    for name in profiles.profile_names():
        profile = profiles.load(name)
        assert {"default_small", "large"} <= set(profile.selection) <= set(profiles.ROLES)
        if profile.priced:
            assert set(profile.selection) == set(profiles.ROLES)
            assert all(model in catalog()["models"] for model in profile.selection.values())


def test_the_three_profiles_are_aws_eu_cloud_and_local():
    assert profiles.profile_names() == ["aws", "eu-cloud", "local"]


def test_an_unknown_profile_fails_closed_and_names_the_choices(monkeypatch):
    for name in ("eu-sovereign", "eu-cloudd", "AWS"):
        monkeypatch.setenv("DECISIONOPS_PROFILE", name)
        with pytest.raises(ValueError, match="aws, eu-cloud, local"):
            profiles.validate()


def test_the_eu_profile_needs_its_key_at_startup_not_on_the_first_request(monkeypatch):
    monkeypatch.setenv("DECISIONOPS_PROFILE", "eu-cloud")
    monkeypatch.delenv("MISTRAL_API_KEY")
    with pytest.raises(ValueError, match="MISTRAL_API_KEY"):
        profiles.validate()
    profiles.validate(require_key=False)  # a check that does not call the provider
    monkeypatch.setenv("DECISIONOPS_PROFILE", "local")
    assert profiles.validate().name == "local"  # a local server needs no key


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://api.mistral.ai/v1",
        "http://api.eu.mistral.ai/v1",
        "https://user:pw@api.eu.mistral.ai/v1",
        "https://api.eu.mistral.ai/v1?x=1",
        "https://example.com/v1",
    ],
)
def test_a_hosted_profile_cannot_point_at_an_unapproved_endpoint(monkeypatch, endpoint):
    table = json.loads(json.dumps(catalog()))
    table["profiles"]["eu-cloud"]["endpoint"] = endpoint
    monkeypatch.setattr(profiles, "catalog", lambda: table)
    with pytest.raises(ValueError, match="approved"):
        profiles.load("eu-cloud")


def test_ovhcloud_is_an_approved_host_but_ships_no_model_or_price(monkeypatch):
    table = json.loads(json.dumps(catalog()))
    table["profiles"]["eu-cloud"]["endpoint"] = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1"
    monkeypatch.setattr(profiles, "catalog", lambda: table)
    assert profiles.load("eu-cloud").endpoint.startswith("https://oai.endpoints.kepler")
    table["profiles"]["eu-cloud"]["selection"]["large"] = "gpt-oss-120b"  # not priced here
    with pytest.raises(ValueError, match="no price"):
        profiles.load("eu-cloud")


def test_a_profile_with_an_unpriced_model_is_refused(monkeypatch):
    table = json.loads(json.dumps(catalog()))
    table["profiles"]["eu-cloud"]["selection"]["large"] = "unpriced-model"
    monkeypatch.setattr(profiles, "catalog", lambda: table)
    with pytest.raises(ValueError, match="no price"):
        profiles.load("eu-cloud")


def test_the_dense_policy_lookup_is_off_where_it_needs_titan_embeddings(monkeypatch):
    from decisionops.store.policy_search import _titan_policy_search

    assert profiles.load("aws").dense_policy_lookup is True
    assert profiles.load("eu-cloud").dense_policy_lookup is False
    assert profiles.load("local").dense_policy_lookup is False
    for name in ("eu-cloud", "local"):
        monkeypatch.setenv("DECISIONOPS_PROFILE", name)
        assert _titan_policy_search(None, "return policy", {"limit": 5}, None) is None


def test_the_status_page_says_which_provider_and_where(monkeypatch):
    summaries = {}
    for name in ("aws", "eu-cloud", "local"):
        monkeypatch.setenv("DECISIONOPS_PROFILE", name)
        summaries[name] = profiles.summary()
    assert summaries["eu-cloud"]["provider"] == "openai_compatible"
    assert "EU and EFTA" in summaries["eu-cloud"]["data_location"]
    assert summaries["eu-cloud"]["roles"]["large"] == "mistral-small-latest"
    assert "not sovereignty" in summaries["aws"]["data_location"]
    assert "never leaves" in summaries["local"]["data_location"]


def test_status_json_names_the_active_profile_and_its_data_location(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from decisionops.api import public_status

    snapshot = {
        "available": True,
        "provider": "available",
        "daily_cap_nanos": 10**9,
        "daily_used_nanos": 0,
        "monthly_cap_nanos": 10**10,
        "monthly_used_nanos": 0,
    }
    monkeypatch.setattr(public_status, "budget", lambda: SimpleNamespace(snapshot=lambda: snapshot))
    monkeypatch.setattr(public_status, "public_models", lambda: True)
    app = FastAPI()
    app.include_router(public_status.make_status_router())
    for name, provider in (("aws", "bedrock"), ("eu-cloud", "openai_compatible")):
        monkeypatch.setenv("DECISIONOPS_PROFILE", name)
        body = TestClient(app).get("/status.json").json()
        assert body["profile"]["name"] == name and body["profile"]["provider"] == provider
        assert body["profile"]["data_location"] and body["mode"] == "live_models"
        assert "roles" not in body["profile"] and "test-key" not in json.dumps(body)


# --- the owner's model check -------------------------------------------------------------------------


def test_the_model_check_reports_missing_models_without_a_key_in_its_output(monkeypatch):
    import runpy

    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(
            200, json={"data": [{"id": "ministral-3b-latest"}, {"id": "ministral-8b-latest"}]}
        )

    module = runpy.run_path("scripts/check_provider_models.py")
    result = module["check"](profiles.load("eu-cloud"), httpx.MockTransport(handler))
    assert result["default_small"] == ("ministral-3b-latest", True)
    assert result["large"] == ("mistral-small-latest", False)
    assert str(seen[0].url) == f"{EU}/models" and seen[0].headers["authorization"].startswith(
        "Bearer "
    )
    monkeypatch.delenv("MISTRAL_API_KEY")
    with pytest.raises(ValueError, match="MISTRAL_API_KEY"):
        module["served_models"](profiles.load("eu-cloud"))

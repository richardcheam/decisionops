"""Deployment profiles: one setting picks the provider, and every provider runs under the same meter.

No paid or remote calls: the providers are fakes (a boto3-style client and an httpx mock transport).
"""

import base64
import json
from types import SimpleNamespace

import httpx
import pytest

from decisionops.llm import profiles
from decisionops.llm.public_bedrock import MeteredClient, PublicBedrockModel, catalog
from decisionops.llm.public_mistral import (
    MeteredMistralTransport,
    MistralUnavailable,
    PublicMistralModel,
)
from decisionops.llm.spend import SpendLimit, charge_nanos

EU = "https://api.eu.mistral.ai/v1"


@pytest.fixture(autouse=True)
def fake_key(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "test-key-not-real")
    monkeypatch.delenv("DECISIONOPS_PROFILE", raising=False)
    monkeypatch.delenv("MISTRAL_BASE_URL", raising=False)
    monkeypatch.setattr("decisionops.llm.public_bedrock.sleep", lambda _: None)
    monkeypatch.setattr("decisionops.llm.public_mistral.sleep", lambda _: None)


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


# --- the two providers behind one small interface ---------------------------------------------------


class BedrockSide:
    name = "aws"
    refusal = ValueError

    def __init__(self, ledger, behaviour):
        self.profile = profiles.load("aws")
        self.dispatched = 0

        def converse(**kwargs):
            self.dispatched += 1
            return behaviour.bedrock(kwargs)

        self.gateway = MeteredClient(SimpleNamespace(converse=converse), ledger, catalog())
        self.meter = self.gateway

    def call(self, model, max_tokens):
        return self.gateway.converse(modelId=model, inferenceConfig={"maxTokens": max_tokens})


class MistralSide:
    name = "eu-sovereign"
    refusal = MistralUnavailable

    def __init__(self, ledger, behaviour):
        self.profile = profiles.load("eu-sovereign")
        self.dispatched = 0

        def handler(request):
            self.dispatched += 1
            return behaviour.mistral(request)

        self.meter = MeteredMistralTransport(
            httpx.MockTransport(handler), ledger, catalog(), self.profile
        )
        self.client = httpx.Client(base_url=EU, transport=self.meter)

    def call(self, model, max_tokens):
        reply = self.client.post(
            "/chat/completions",
            json={"model": model, "messages": [], "max_tokens": max_tokens},
        )
        return reply.json()


class Behaviour:
    """What the fake provider does. Subclassed per scenario so both sides behave alike."""

    usage = (100, 10)

    def bedrock(self, _):
        return {
            "output": {"message": {"role": "assistant", "content": [{"text": "{}"}]}},
            "stopReason": "end_turn",
            "usage": {"inputTokens": self.usage[0], "outputTokens": self.usage[1]},
        }

    def mistral(self, _):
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

    def mistral(self, request):
        raise httpx.ReadTimeout("timed out", request=request)


class Throttled(Behaviour):
    def bedrock(self, _):
        from botocore.exceptions import ClientError

        raise ClientError({"Error": {"Code": "ThrottlingException"}}, "Converse")

    def mistral(self, _):
        return httpx.Response(429, json={"message": "slow down"})


class ServerError(Behaviour):
    def bedrock(self, _):
        from botocore.exceptions import ClientError

        raise ClientError({"Error": {"Code": "InternalServerException"}}, "Converse")

    def mistral(self, _):
        return httpx.Response(503, text="unavailable")


SIDES = [BedrockSide, MistralSide]


def role(side, name="default_small"):
    return side.profile.selection[name]


# --- the same limits for every provider -------------------------------------------------------------


@pytest.mark.parametrize("Side", SIDES)
def test_reserve_before_dispatch_and_settle_from_the_providers_own_usage(Side):
    ledger = Ledger()
    side = Side(ledger, Behaviour())
    model = role(side)
    side.call(model, 48)
    maximum_input = catalog()["models"][model]["max_input_tokens"]
    assert ledger.reserved == [sum(charge_nanos(catalog(), model, maximum_input, 48).values())]
    assert ledger.settled == [(1, sum(charge_nanos(catalog(), model, 100, 10).values()), True)]
    assert side.dispatched == 1


@pytest.mark.parametrize("Side", SIDES)
def test_an_exhausted_cap_never_dispatches(Side):
    ledger = Ledger(cap=1)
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


# --- the Mistral adapter in particular --------------------------------------------------------------


def request(**changes):
    body = {"model": "ministral-3b-latest", "messages": [], "max_tokens": 48}
    body.update(changes)
    url = changes.pop("_url", f"{EU}/chat/completions")
    return httpx.Request("POST", url, json={k: v for k, v in body.items() if k != "_url"})


@pytest.mark.parametrize(
    "bad",
    [
        {"tools": [{"type": "function"}]},
        {"tool_choice": "any"},
        {"stream": True},
        {"n": 4},
        {"model": "mistral-large-latest"},
    ],
)
def test_the_mistral_allowlist_refuses_options_models_and_streaming(bad):
    ledger = Ledger()
    called = []
    meter = MeteredMistralTransport(
        httpx.MockTransport(lambda r: called.append(r)),
        ledger,
        catalog(),
        profiles.load("eu-sovereign"),
    )
    with pytest.raises(MistralUnavailable):
        meter.handle_request(request(**bad))
    assert called == [] and ledger.reserved == []


@pytest.mark.parametrize(
    "url",
    [
        "https://api.mistral.ai/v1/chat/completions",  # the global endpoint: no commitment about location
        "https://api.us.mistral.ai/v1/chat/completions",
        "http://api.eu.mistral.ai/v1/chat/completions",
        "https://api.eu.mistral.ai/v1/embeddings",
        "https://api.eu.mistral.ai/v1/chat/completions?x=1",
        "https://example.com/v1/chat/completions",
    ],
)
def test_the_mistral_meter_calls_only_the_eu_chat_endpoint(url):
    ledger = Ledger()
    called = []
    meter = MeteredMistralTransport(
        httpx.MockTransport(lambda r: called.append(r)),
        ledger,
        catalog(),
        profiles.load("eu-sovereign"),
    )
    with pytest.raises(MistralUnavailable):
        meter.handle_request(request(_url=url))
    assert called == [] and ledger.reserved == []


def test_a_definite_refusal_settles_at_zero_with_the_status_as_the_code():
    ledger = Ledger()
    side = MistralSide(ledger, SimpleNamespace(mistral=lambda r: httpx.Response(401, json={})))
    with pytest.raises(ValueError):
        side.call(role(side), 48)
    assert ledger.settled == [(1, 0, False)]
    assert (side.meter.failure, side.meter.failure_code) == ("access", "401")


def test_a_reply_without_usage_is_not_trusted_and_keeps_its_reservation():
    ledger = Ledger()
    side = MistralSide(ledger, SimpleNamespace(mistral=lambda r: httpx.Response(200, json={})))
    with pytest.raises(MistralUnavailable, match="usage"):
        side.call(role(side), 48)
    assert ledger.settled == [] and ledger.unavailable_calls == [1]


def test_the_model_reads_json_through_the_meter_and_the_key_stays_in_the_header():
    seen = []

    def handler(req):
        seen.append(req)
        return (
            Behaviour()
            .mistral(req)
            .__class__(
                200,
                json={
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": '{"kind": "status"}'},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 5},
                },
            )
        )

    ledger = Ledger()
    model = PublicMistralModel(
        "default_small",
        profile=profiles.load("eu-sovereign"),
        transport=httpx.MockTransport(handler),
        ledger=ledger,
        prices=catalog(),
    )
    schema = {
        "type": "object",
        "properties": {"kind": {"type": "string"}},
        "required": ["kind"],
        "additionalProperties": False,
    }
    assert model.extract_json("Classify.", {"text": "where is my parcel"}, schema) == {
        "kind": "status"
    }
    (sent,) = seen
    assert (
        sent.url.host == "api.eu.mistral.ai"
        and sent.headers["authorization"] == "Bearer test-key-not-real"
    )
    assert b"test-key-not-real" not in sent.content
    body = json.loads(sent.content)
    assert body["model"] == "ministral-3b-latest" and body["max_tokens"] == 512
    assert ledger.settled == [
        (1, sum(charge_nanos(catalog(), "ministral-3b-latest", 50, 5).values()), True)
    ]


def test_a_photo_is_read_by_the_vision_role_through_the_same_meter():
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": '{"address_text": "9 rue des Lilas"}',
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 900, "completion_tokens": 20},
            },
        )

    ledger = Ledger()
    model = PublicMistralModel(
        "vision",
        profile=profiles.load("eu-sovereign"),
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
    body = seen[0]
    assert body["model"] == "ministral-8b-latest"
    assert base64.b64encode(png).decode() in json.dumps(body["messages"])
    assert len(ledger.settled) == 1


# --- choosing and validating a profile --------------------------------------------------------------


def test_aws_is_the_default_and_selects_bedrock_models():
    assert profiles.active().name == "aws"
    model = profiles.role_model("large")
    assert isinstance(model, PublicBedrockModel) and model.model == catalog()["selection"]["large"]


def test_eu_sovereign_selects_mistral_on_the_eu_endpoint_whatever_the_environment_says(monkeypatch):
    monkeypatch.setenv("DECISIONOPS_PROFILE", "eu-sovereign")
    monkeypatch.setenv("MISTRAL_BASE_URL", "https://api.mistral.ai/v1")  # the global endpoint
    for name in profiles.ROLES:
        model = profiles.role_model(name)
        assert isinstance(model, PublicMistralModel)
        assert model.endpoint == EU and model.model == profiles.active().selection[name]


def test_every_role_of_every_profile_has_a_model_and_a_price():
    for name in profiles.profile_names():
        profile = profiles.load(name)
        assert set(profile.selection) == set(profiles.ROLES)
        assert all(model in catalog()["models"] for model in profile.selection.values())


def test_an_unknown_profile_fails_closed_and_names_the_choices(monkeypatch):
    monkeypatch.setenv("DECISIONOPS_PROFILE", "eu-sovereing")
    with pytest.raises(ValueError, match="aws, eu-sovereign"):
        profiles.validate()


def test_the_sovereign_profile_needs_its_key_at_startup_not_on_the_first_request(monkeypatch):
    monkeypatch.setenv("DECISIONOPS_PROFILE", "eu-sovereign")
    monkeypatch.delenv("MISTRAL_API_KEY")
    with pytest.raises(ValueError, match="MISTRAL_API_KEY"):
        profiles.validate()
    profiles.validate(require_key=False)  # a check that does not call the provider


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
def test_a_profile_cannot_point_at_an_unapproved_endpoint(monkeypatch, endpoint):
    table = json.loads(json.dumps(catalog()))
    table["profiles"]["eu-sovereign"]["endpoint"] = endpoint
    monkeypatch.setattr(profiles, "catalog", lambda: table)
    with pytest.raises(ValueError, match="approved HTTPS endpoint"):
        profiles.load("eu-sovereign")


def test_a_profile_with_an_unpriced_model_is_refused(monkeypatch):
    table = json.loads(json.dumps(catalog()))
    table["profiles"]["eu-sovereign"]["selection"]["large"] = "unpriced-model"
    monkeypatch.setattr(profiles, "catalog", lambda: table)
    with pytest.raises(ValueError, match="no price"):
        profiles.load("eu-sovereign")


def test_the_dense_policy_lookup_is_off_where_it_needs_titan_embeddings(monkeypatch):
    from decisionops.store.policy_search import _titan_policy_search

    assert profiles.load("aws").dense_policy_lookup is True
    assert profiles.load("eu-sovereign").dense_policy_lookup is False
    monkeypatch.setenv("DECISIONOPS_PROFILE", "eu-sovereign")
    assert _titan_policy_search(None, "return policy", {"limit": 5}, None) is None


def test_the_status_page_says_which_provider_and_where(monkeypatch):
    monkeypatch.setenv("DECISIONOPS_PROFILE", "eu-sovereign")
    summary = profiles.summary()
    assert summary["provider"] == "mistral" and "EU and EFTA" in summary["data_location"]
    assert summary["roles"]["large"] == "mistral-small-latest"
    monkeypatch.setenv("DECISIONOPS_PROFILE", "aws")
    assert "not sovereignty" in profiles.summary()["data_location"]


# --- the owner's model check -------------------------------------------------------------------------


def test_the_model_check_reports_missing_models_without_a_key_in_its_output(capsys, monkeypatch):
    import runpy

    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(
            200, json={"data": [{"id": "ministral-3b-latest"}, {"id": "ministral-8b-latest"}]}
        )

    module = runpy.run_path("scripts/check_provider_models.py")
    result = module["check"](profiles.load("eu-sovereign"), httpx.MockTransport(handler))
    assert result["default_small"] == ("ministral-3b-latest", True)
    assert result["large"] == ("mistral-small-latest", False)
    assert str(seen[0].url) == f"{EU}/models" and seen[0].headers["authorization"].startswith(
        "Bearer "
    )
    monkeypatch.delenv("MISTRAL_API_KEY")
    with pytest.raises(ValueError, match="MISTRAL_API_KEY"):
        module["served_models"](profiles.load("eu-sovereign"))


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
    for name, provider in (("aws", "bedrock"), ("eu-sovereign", "mistral")):
        monkeypatch.setenv("DECISIONOPS_PROFILE", name)
        body = TestClient(app).get("/status.json").json()
        assert body["profile"]["name"] == name and body["profile"]["provider"] == provider
        assert body["profile"]["data_location"] and body["mode"] == "live_models"
        assert "roles" not in body["profile"] and "test-key" not in json.dumps(body)

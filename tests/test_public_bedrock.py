"""Provider calls use a metered client and can't be made outside its allowlist."""

from types import SimpleNamespace

import pytest
import json

from decisionops.llm.public_bedrock import MeteredClient, PublicBedrockModel, catalog
from decisionops.llm.spend import SpendLimit


class Ledger:
    def __init__(self):
        self.reserved = []
        self.settled = []

    def reserve(self, maximum, attribution=None):
        self.reserved.append(maximum)
        self.attributions = [*getattr(self, "attributions", []), attribution]
        return len(self.reserved)

    def settle(self, reservation, actual):
        self.settled.append((reservation, actual))


@pytest.mark.parametrize("fenced", [False, True])
def test_model_reuses_existing_typed_specialist_contract(fenced):
    request = {
        "binding": {"run_id": "test"},
        "features": {
            "specialist": "order",
            "allowed_actions": [{"kind": "read", "tool": "payment"}],
        },
    }
    ledger = Ledger()

    def converse(**kwargs):
        assert ledger.reserved
        assert kwargs["modelId"] == catalog()["selection"]["default_small"]
        raw = json.dumps({"index": 0})
        if fenced:
            fence = chr(96) * 3
            raw = f"{fence}json\n{raw}\n{fence}"
        return {
            "output": {"message": {"role": "assistant", "content": [{"text": raw}]}},
            "stopReason": "end_turn",
            "usage": {"inputTokens": 100, "outputTokens": 10, "totalTokens": 110},
            "metrics": {"latencyMs": 1},
        }

    model = PublicBedrockModel(
        gateway=MeteredClient(SimpleNamespace(converse=converse), ledger, catalog())
    )
    assert model.specialist(request, timeout_ms=1000, cancel=None) == {
        "run_id": "test",
        "action": request["features"]["allowed_actions"][0],
    }
    assert ledger.settled == [(1, 5320)]


def test_cap_and_disallowed_model_never_dispatch():
    def exhausted(_, attribution=None):
        raise SpendLimit("test cap")

    def unexpected(**_):
        pytest.fail("unmetered dispatch")

    gateway = MeteredClient(
        SimpleNamespace(converse=unexpected), SimpleNamespace(reserve=exhausted), catalog()
    )
    with pytest.raises(SpendLimit):
        gateway.converse(
            modelId=catalog()["selection"]["default_small"], inferenceConfig={"maxTokens": 48}
        )
    with pytest.raises(ValueError, match="Unapproved"):
        gateway.converse(modelId="other", inferenceConfig={"maxTokens": 48})


def test_provider_outage_retains_uncertain_reservation(monkeypatch):
    from botocore.exceptions import ReadTimeoutError

    ledger = Ledger()
    failures = []
    monkeypatch.setattr(ledger, "unavailable", failures.append, raising=False)

    def outage(**_):
        raise ReadTimeoutError(endpoint_url="https://synthetic.invalid")

    gateway = MeteredClient(SimpleNamespace(converse=outage), ledger, catalog())
    with pytest.raises(ValueError, match="Bedrock unavailable"):
        gateway.converse(
            modelId=catalog()["selection"]["default_small"], inferenceConfig={"maxTokens": 48}
        )
    assert len(ledger.reserved) == 1
    assert ledger.settled == []
    assert failures == [1]


def test_titan_model_and_token_usage_are_metered():
    from io import BytesIO

    ledger = Ledger()

    def embed(**kwargs):
        assert ledger.reserved
        assert kwargs["modelId"] == catalog()["selection"]["embedding"]
        return {"body": BytesIO(b'{"embedding":[0.5],"inputTextTokenCount":50}')}

    gateway = MeteredClient(SimpleNamespace(invoke_model=embed), ledger, catalog())
    assert gateway.embed("What is the shop policy?") == [0.5]
    assert ledger.settled == [(1, 1000)]


def test_local_demo_uses_the_production_catalog_without_enabling_public_auth(monkeypatch):
    from decisionops.llm.public_bedrock import local_bedrock, metered_bedrock, public_demo

    monkeypatch.delenv("COMMERCE_PUBLIC_DEMO", raising=False)
    monkeypatch.setenv("COMMERCE_STAFF_INVESTIGATION_MODE", "bedrock")
    assert local_bedrock() and metered_bedrock() and not public_demo()
    assert PublicBedrockModel().model == catalog()["selection"]["default_small"]


def test_local_policy_lookup_cannot_select_an_unmetered_embedder(monkeypatch):
    from datetime import date

    from decisionops.store import policy_search

    monkeypatch.delenv("COMMERCE_PUBLIC_DEMO", raising=False)
    monkeypatch.setenv("COMMERCE_STAFF_INVESTIGATION_MODE", "bedrock")
    monkeypatch.setenv("COMMERCE_POLICY_SEARCH_MODE", "dense")
    monkeypatch.setenv("COMMERCE_POLICY_EMBEDDING_PROVIDER", "bedrock")
    ledger_route = []

    def titan(*args):
        ledger_route.append(args[1])
        return []

    monkeypatch.setattr(policy_search, "_titan_policy_search", titan)
    assert (
        policy_search.configured_search_policy(
            None, "parcel loss", store_id="demo-store", language="en", as_of=date(2026, 12, 7)
        )
        == []
    )
    assert ledger_route == ["parcel loss"]


def test_attribution_names_the_step_and_never_crosses_threads():
    from threading import Thread

    from decisionops.llm.public_bedrock import ATTRIBUTION, attributed

    seen = []
    with attributed("ARUN-1", "SCALL-1"):
        seen.append(ATTRIBUTION.get())
        worker = Thread(target=lambda: seen.append(ATTRIBUTION.get()))
        worker.start()
        worker.join()
    seen.append(ATTRIBUTION.get())
    assert seen == [{"run_id": "ARUN-1", "step": "SCALL-1"}, None, None]


# --- throttling retries and forced tool use (M19 part C) -------------------------------------------


def _client_error(code):
    from botocore.exceptions import ClientError

    return ClientError({"Error": {"Code": code, "Message": "x"}}, "Converse")


def _ok(**_):
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": "{}"}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 10, "outputTokens": 2, "totalTokens": 12},
    }


def test_a_throttled_call_is_retried_twice_with_backoff_and_counted_apart(monkeypatch):
    from decisionops.llm import public_bedrock

    waits = []
    monkeypatch.setattr(public_bedrock, "sleep", waits.append)
    ledger, calls = Ledger(), []

    def converse(**kwargs):
        calls.append(kwargs)
        if len(calls) < 3:
            raise _client_error("ThrottlingException")
        return _ok()

    gateway = MeteredClient(SimpleNamespace(converse=converse), ledger, catalog())
    gateway.converse(
        modelId=catalog()["selection"]["default_small"], inferenceConfig={"maxTokens": 48}
    )
    assert len(calls) == 3 and gateway.retries == 2 and waits == [0.4, 1.2]
    assert (
        len(ledger.reserved) == 1 and len(ledger.settled) == 1
    )  # one reservation for the whole call
    assert gateway.failure is None


def test_throttling_beyond_two_retries_fails_and_says_why(monkeypatch):
    from decisionops.llm import public_bedrock

    monkeypatch.setattr(public_bedrock, "sleep", lambda _: None)
    ledger, unavailable = Ledger(), []
    monkeypatch.setattr(ledger, "unavailable", unavailable.append, raising=False)
    ledger.settle = lambda reservation, actual, available=True: unavailable.append(
        ("settled", available)
    )
    attempts = []

    def converse(**_):
        attempts.append(1)
        raise _client_error("ThrottlingException")

    gateway = MeteredClient(SimpleNamespace(converse=converse), ledger, catalog())
    with pytest.raises(ValueError, match="Bedrock unavailable"):
        gateway.converse(
            modelId=catalog()["selection"]["default_small"], inferenceConfig={"maxTokens": 48}
        )
    assert len(attempts) == 3 and gateway.retries == 2 and gateway.failure == "throttling"


@pytest.mark.parametrize(
    "code", ["ValidationException", "AccessDeniedException", "InternalServerException"]
)
def test_only_throttling_is_retried(monkeypatch, code):
    from decisionops.llm import public_bedrock

    monkeypatch.setattr(public_bedrock, "sleep", lambda _: pytest.fail("no backoff expected"))
    ledger = Ledger()
    monkeypatch.setattr(ledger, "unavailable", lambda _: None, raising=False)
    ledger.settle = lambda *a, **k: None
    attempts = []

    def converse(**_):
        attempts.append(1)
        raise _client_error(code)

    gateway = MeteredClient(SimpleNamespace(converse=converse), ledger, catalog())
    with pytest.raises(ValueError):
        gateway.converse(
            modelId=catalog()["selection"]["default_small"], inferenceConfig={"maxTokens": 48}
        )
    assert len(attempts) == 1 and gateway.retries == 0


def test_a_timeout_is_classified_as_a_timeout(monkeypatch):
    from botocore.exceptions import ReadTimeoutError

    ledger = Ledger()
    monkeypatch.setattr(ledger, "unavailable", lambda _: None, raising=False)

    def outage(**_):
        raise ReadTimeoutError(endpoint_url="https://synthetic.invalid")

    gateway = MeteredClient(SimpleNamespace(converse=outage), ledger, catalog())
    with pytest.raises(ValueError):
        gateway.converse(
            modelId=catalog()["selection"]["default_small"], inferenceConfig={"maxTokens": 48}
        )
    assert gateway.failure == "timeout"


TOOL = {
    "tools": [
        {
            "toolSpec": {
                "name": "decisionops_extraction",
                "description": "Return the answer.",
                "inputSchema": {"json": {"type": "object"}},
            }
        }
    ],
    "toolChoice": {"tool": {"name": "decisionops_extraction"}},
}


def test_only_one_forced_extraction_tool_is_allowed_through_the_metered_client():
    from decisionops.llm.public_bedrock import forced_tool

    assert forced_tool(TOOL)
    second = {**TOOL, "tools": [*TOOL["tools"], TOOL["tools"][0]]}
    other = json.loads(json.dumps(TOOL).replace("decisionops_extraction", "send_email"))
    auto = {**TOOL, "toolChoice": {"auto": {}}}
    extra = {**TOOL, "extra": 1}
    assert not any(forced_tool(bad) for bad in (second, other, auto, extra, None, {}, []))
    ledger, seen = Ledger(), []
    gateway = MeteredClient(
        SimpleNamespace(converse=lambda **kw: (seen.append(kw), _ok())[1]), ledger, catalog()
    )
    small = catalog()["selection"]["default_small"]
    gateway.converse(modelId=small, inferenceConfig={"maxTokens": 48}, toolConfig=TOOL)
    assert seen[0]["toolConfig"] == TOOL
    with pytest.raises(ValueError, match="Unsupported"):
        gateway.converse(modelId=small, inferenceConfig={"maxTokens": 48}, toolConfig=other)


def _tool_reply(blocks, stop="tool_use"):
    return {
        "output": {"message": {"role": "assistant", "content": blocks}},
        "stopReason": stop,
        "usage": {"inputTokens": 20, "outputTokens": 5, "totalTokens": 25},
    }


def _use(args, name="decisionops_extraction"):
    return {"toolUse": {"toolUseId": "t1", "name": name, "input": args}}


def _tool_model(reply, seen=None):
    def converse(**kwargs):
        if seen is not None:
            seen.append(kwargs)
        return reply

    model = PublicBedrockModel(
        gateway=MeteredClient(SimpleNamespace(converse=converse), Ledger(), catalog())
    )
    model.structured = "tool"
    return model


SCHEMA = {
    "type": "object",
    "properties": {"reply": {"type": "string"}},
    "required": ["reply"],
    "additionalProperties": False,
}


def test_forced_tool_use_returns_the_tool_arguments_and_sends_a_forced_choice():
    from decisionops.llm.public_bedrock import forced_tool

    seen = []
    model = _tool_model(_tool_reply([_use({"reply": "hello"})]), seen)
    assert model.extract_json("Answer.", {"message": "hi"}, SCHEMA) == {"reply": "hello"}
    config = seen[0]["toolConfig"]
    assert forced_tool(config)
    assert config["tools"][0]["toolSpec"]["inputSchema"]["json"] == SCHEMA


@pytest.mark.parametrize(
    "reply",
    [
        _tool_reply([{"text": '{"reply": "hello"}'}], "end_turn"),  # plain text, no tool call
        _tool_reply([_use({"reply": "a"}), _use({"reply": "b"})]),  # two calls
        _tool_reply([_use({"reply": "a"}, name="send_email")]),  # a different tool
        _tool_reply([_use({"reply": "a"})], "max_tokens"),  # cut off
        _tool_reply(
            [_use({"reply": "a"}), {"text": "and also"}]
        ),  # a tool call with extra text still passes below
    ][:4],
)
def test_forced_tool_use_keeps_the_strict_parser(reply):
    with pytest.raises(ValueError):
        _tool_model(reply).extract_json("Answer.", {"message": "hi"}, SCHEMA)


def test_forced_tool_use_rejects_deeply_nested_arguments():
    nested = value = {}
    for _ in range(20):
        value["a"] = {}
        value = value["a"]
    with pytest.raises(ValueError, match="nested"):
        _tool_model(_tool_reply([_use(nested)])).extract_json("Answer.", {"message": "hi"}, SCHEMA)


def test_prompt_json_stays_the_default_and_never_sends_a_tool(monkeypatch):
    monkeypatch.delenv("COMMERCE_STRUCTURED_OUTPUT", raising=False)
    seen = []
    reply = _ok()
    reply["output"]["message"]["content"] = [{"text": '{"reply": "hello"}'}]

    def converse(**kwargs):
        seen.append(kwargs)
        return reply

    model = PublicBedrockModel(
        gateway=MeteredClient(SimpleNamespace(converse=converse), Ledger(), catalog())
    )
    assert model.structured_output() == "prompt"
    assert model.extract_json("Answer.", {"message": "hi"}, SCHEMA) == {"reply": "hello"}
    assert "toolConfig" not in seen[0]
    monkeypatch.setenv("COMMERCE_STRUCTURED_OUTPUT", "tool")
    assert model.structured_output() == "tool"


def test_per_model_output_path_defaults_follow_the_part_c_measurements(monkeypatch):
    from decisionops.llm.model import ChatModel

    monkeypatch.delenv("COMMERCE_STRUCTURED_OUTPUT", raising=False)

    def path(model, **extra):
        item = ChatModel.__new__(ChatModel)
        item.model = model
        for key, value in extra.items():
            setattr(item, key, value)
        return item.structured_output()

    assert path("eu.amazon.nova-lite-v1:0") == "tool"  # echoes the schema when asked in the prompt
    assert path("eu.amazon.nova-micro-v1:0") == "prompt"
    assert path("mistral.devstral-2-123b") == "prompt"  # does not support forced tool choice
    assert (
        path("eu.amazon.nova-lite-v1:0", structured="prompt") == "prompt"
    )  # an explicit choice wins
    monkeypatch.setenv("COMMERCE_STRUCTURED_OUTPUT", "prompt")
    assert path("eu.amazon.nova-lite-v1:0") == "prompt"

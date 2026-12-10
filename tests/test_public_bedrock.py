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

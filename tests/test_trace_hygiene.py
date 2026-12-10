"""Langfuse hygiene: every trace has one named root, and no model call is a root."""

from pathlib import Path
import tomllib
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, LLMResult
import pytest

from decisionops.agents import observability
from decisionops.agents.observability import (
    ROOT_NAMES,
    LangfuseSink,
    SafeTracer,
    model_label,
    model_trace_config,
    traced_turn,
)
from tests.test_copilot import copilot_app, drain  # noqa: F401  (fixture)

PRICED = set(
    tomllib.loads((Path(__file__).resolve().parents[1] / "config/model_costs.toml").read_text())[
        "models"
    ]
)


class FakeObservation:
    def __init__(self, client, kwargs):
        self.client, self.kwargs = client, kwargs
        self.id = f"span-{len(client.observations)}"
        self.updates = []

    def update(self, **fields):
        self.updates.append(fields)

    def end(self):
        pass


class FakeClient:
    """Records start_observation calls the way Langfuse would see them."""

    def __init__(self):
        self.observations = []
        self.sessions = {}

    def create_trace_id(self, *, seed):
        return seed.ljust(32, "0")[:32]

    def start_observation(self, **kwargs):
        observation = FakeObservation(self, kwargs)
        observation.session = self.current_session
        self.observations.append(observation)
        return observation

    current_session = None


@pytest.fixture
def traced():
    client = FakeClient()
    sink = LangfuseSink(client)
    tracer = SafeTracer(enabled=True, sink=sink)

    from contextlib import contextmanager

    @contextmanager
    def scope(session_id):
        previous, client.current_session = client.current_session, session_id
        try:
            yield
        finally:
            client.current_session = previous

    with (
        patch.object(observability, "_session_scope", scope),
        patch.object(observability, "configured_tracer", lambda: tracer),
        patch("decisionops.chat.assistant.configured_tracer", lambda: tracer),
    ):
        yield tracer, client


def model_call(config, text='{"tools": []}'):
    callback = config["callbacks"][0]
    callback.on_chat_model_start({}, [[HumanMessage(content="hello")]])
    callback.on_llm_end(
        LLMResult(
            generations=[
                [
                    ChatGeneration(
                        message=AIMessage(
                            content=text,
                            usage_metadata={
                                "input_tokens": 5,
                                "output_tokens": 2,
                                "total_tokens": 7,
                            },
                        )
                    )
                ]
            ]
        )
    )


def audit(tracer, client):
    """Assert the invariants on everything exported; return roots by trace id."""
    assert tracer.flush(2)
    roots = {}
    for observation in client.observations:
        context = observation.kwargs["trace_context"]
        name = observation.kwargs["name"]
        assert "unknown" not in name.lower(), name
        if "parent_span_id" not in context:
            assert observation.kwargs["as_type"] != "generation", f"orphan generation {name}"
            assert not name.startswith("model:"), f"model root {name}"
            assert name in ROOT_NAMES, f"unnamed or unexpected root {name!r}"
            assert context["trace_id"] not in roots, "two roots in one trace"
            roots[context["trace_id"]] = observation
        else:
            assert context["trace_id"] in roots or any(
                o.id == context["parent_span_id"] for o in client.observations
            )
        if observation.kwargs["as_type"] == "generation":
            assert observation.kwargs["model"] in PRICED or observation.kwargs["model"].startswith(
                "ollama/"
            )
    return roots


def test_a_model_call_with_no_active_turn_is_not_traced_at_all(traced):
    tracer, client = traced
    assert model_trace_config(model="eu.amazon.nova-micro-v1:0") is None
    # Even a hand-built orphan record never reaches Langfuse.
    tracer.emit("orphan-run", "model", model="eu.amazon.nova-micro-v1:0", node="worker")
    tracer.emit("orphan-run", "model", attempt=1, model="eu.amazon.nova-micro-v1:0")
    tracer.emit("orphan-run", "tool", attempt=1, tool="payment")
    assert tracer.flush(2)
    assert client.observations == []


def test_public_bedrock_extract_json_without_a_turn_is_untraced(traced):
    from decisionops.llm.public_bedrock import PublicBedrockModel

    model = object.__new__(PublicBedrockModel)
    model.model = "eu.amazon.nova-micro-v1:0"
    assert model._trace() is None
    with traced_turn("Case insight"):
        assert model._trace() is not None


def test_one_name_per_model_and_it_matches_the_price_table():
    for name in PRICED:
        assert model_label(name) == name
        assert model_label("bedrock/" + name) == name
    assert model_label("qwen35-local:2b") == "ollama/qwen35-local:2b"
    assert model_label("ollama/qwen35-local:2b") == "ollama/qwen35-local:2b"
    assert model_label(None) == "unspecified"


def test_staff_assistant_turn_nests_its_model_calls_under_one_named_root(traced):
    from decisionops.chat import assistant

    tracer, client = traced

    def extract(prompt, features, schema, *, timeout, config=None):
        model_call(config)
        return {"reads": []}

    assistant.ask(
        extract, lambda *a: {}, "hello", model="bedrock/eu.amazon.nova-micro-v1:0", staff_id="s1"
    )
    roots = audit(tracer, client)
    assert [r.kwargs["name"] for r in roots.values()] == ["Staff assistant turn"]
    generations = [o for o in client.observations if o.kwargs["as_type"] == "generation"]
    assert generations
    assert {g.kwargs["model"] for g in generations} == {"eu.amazon.nova-micro-v1:0"}


def test_copilot_turn_is_the_root_with_the_conversation_as_its_session(copilot_app, traced):  # noqa: F811
    from base64 import b64encode
    import uuid

    from decisionops.chat import copilot
    from decisionops.chat.staff import owned

    tracer, client = traced
    engine, api = copilot_app
    headers = {
        "Authorization": "Basic " + b64encode(b"copilot-staff:fictional-copilot-staff").decode()
    }
    identity = api.post("/api/conversations", json={}, headers=headers).json()["id"]

    def extract(prompt, features, schema, *, timeout, config=None):
        model_call(config)
        return {"tools": [{"tool": "get_attention_summary"}]}

    with engine.begin() as c:
        conversation = owned(c, identity, "copilot-staff", "demo-store")
        copilot.message(
            c,
            engine,
            conversation,
            "What needs my attention today?",
            uuid.uuid4().hex,
            role="staff",
            mode="mock-specialists",
            model_name="eu.amazon.nova-micro-v1:0",
            extract=extract,
        )
    roots = audit(tracer, client)
    (root,) = roots.values()
    assert root.kwargs["name"] == "Copilot turn"
    assert root.kwargs["metadata"]["session_id"] == identity
    assert root.session == identity
    # Every observation of the turn was created inside the session scope.
    assert {o.session for o in client.observations} == {identity}
    assert any(o.kwargs["as_type"] == "generation" for o in client.observations)


def test_an_investigation_exports_one_named_root_and_no_model_roots(copilot_app, traced):  # noqa: F811
    from base64 import b64encode
    import uuid

    from decisionops.agents.investigation_worker import work_once

    tracer, client = traced
    engine, api = copilot_app
    headers = {
        "Authorization": "Basic " + b64encode(b"copilot-staff:fictional-copilot-staff").decode()
    }
    identity = api.post("/api/conversations", json={}, headers=headers).json()["id"]
    response = api.post(
        f"/api/conversations/{identity}/copilot",
        json={"message": "Investigate FR-10501", "request_id": uuid.uuid4().hex},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    for _ in range(16):
        work_once(engine, tracer=tracer)
    roots = audit(tracer, client)
    assert roots, "the investigation should have been traced"
    assert {r.kwargs["name"] for r in roots.values()} <= ROOT_NAMES

"""Allowlisted, bounded, fail-open optional tracing; no hosted exports."""

import os
import time
import unittest
from unittest.mock import patch


class TracingTests(unittest.TestCase):
    def test_default_zero_export_and_sanitized_opt_in(self):
        from decisionops.agents.observability import SafeTracer

        events = []
        disabled = SafeTracer(sink=events.append)
        disabled.emit("server-investigation", "node", node="order", customer_text="private")
        self.assertEqual(events, [])
        enabled = SafeTracer(enabled=True, sink=events.append)
        enabled.emit(
            "server-investigation",
            "node",
            node="order",
            tool="payment",
            status="success",
            attempt=2,
            customer_text="private",
            order_id="LYON",
            reason="SECRET-text",
        )
        self.assertTrue(enabled.flush(1))
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["investigation_id"], "server-investigation")
        self.assertEqual(event["attempt"], 2)
        self.assertEqual(event["reason"], "other")
        self.assertNotIn("private", str(events))
        self.assertNotIn("LYON", str(events))
        self.assertNotIn("SECRET", str(events))

    def test_failed_or_slow_export_does_not_block_caller(self):
        from decisionops.agents.observability import SafeTracer

        def sink(_):
            time.sleep(0.1)
            raise RuntimeError("private-token")

        trace = SafeTracer(enabled=True, sink=sink, max_queue=2)
        start = time.monotonic()
        for _ in range(40):
            trace.emit("server-run", "failure", reason="worker_error")
        self.assertLess(time.monotonic() - start, 0.08)
        trace.flush(0.3)
        self.assertGreater(trace.dropped, 0)
        self.assertGreater(trace.errors, 0)

    def test_global_sdk_flags_do_not_enable_export(self):
        from decisionops.agents.observability import configured_tracer

        with patch.dict(
            os.environ,
            {
                "LANGSMITH_TRACING": "true",
                "LANGSMITH_API_KEY": "fictional-not-used",
                "COMMERCE_LANGSMITH_EXPORT": "0",
            },
        ):
            self.assertFalse(configured_tracer().enabled)

    @unittest.skipUnless(
        __import__("importlib.util").util.find_spec("sqlalchemy"), "Requires Commerce SQL profile"
    )
    def test_trace_only_database_inspection_is_off_business_thread(self):
        from decisionops.agents.observability import SafeTracer, observe
        from unittest.mock import patch

        def slow_inspect(*_):
            time.sleep(0.2)
            return {"id": "server-run", "state": "active", "steps": []}

        trace = SafeTracer(enabled=True, sink=lambda _: None)
        with patch("decisionops.agents.runs.inspect", side_effect=slow_inspect):
            start = time.monotonic()
            observe(object(), "server-run", tracer=trace)
            self.assertLess(time.monotonic() - start, 0.08)
            self.assertTrue(trace.flush(1))


def test_langfuse_groups_sanitized_events_by_investigation():
    from unittest.mock import Mock

    from decisionops.agents.observability import LangfuseSink, SafeTracer

    client = Mock()
    client.create_trace_id.return_value = "0" * 32
    tracer = SafeTracer(enabled=True, sink=LangfuseSink(client))
    tracer.emit("synthetic-run", "start", attempt=1)
    tracer.emit(
        "synthetic-run", "tool", attempt=1, tool="payment", prompt="private", status="accepted"
    )
    assert tracer.flush()
    assert client.create_trace_id.call_args.kwargs == {"seed": "synthetic-run"}
    observation = client.start_observation.call_args.kwargs
    assert observation["as_type"] == "tool"
    root = client.start_observation.return_value
    assert observation["trace_context"] == {"trace_id": "0" * 32, "parent_span_id": root.id}
    assert "prompt" not in observation["metadata"]
    assert client.start_observation.return_value.end.call_count == 2  # start marker, tool


def test_model_trace_counts_usage_and_preserves_safe_output():
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from decisionops.agents.observability import SafeTracer, model_trace_config

    events = []
    trace = SafeTracer(enabled=True, sink=events.append)
    config = model_trace_config("synthetic-run", tracer=trace)
    callback = config["callbacks"][0]
    message = AIMessage(
        content="Do not record this",
        usage_metadata={"input_tokens": 4, "output_tokens": 3, "total_tokens": 7},
    )
    callback.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]))
    assert trace.flush()
    assert events[0]["input_tokens"] == 4
    assert events[0]["output_tokens"] == 3
    assert events[0]["total_tokens"] == 7
    assert events[0]["output"] == ["Do not record this"]


def test_langfuse_nests_tool_under_the_run_attempt():
    from unittest.mock import Mock

    from decisionops.agents.observability import LangfuseSink

    client = Mock()
    client.create_trace_id.return_value = "1" * 32
    client.start_observation.return_value.id = "2" * 16
    sink = LangfuseSink(client)
    sink({"investigation_id": "synthetic-run", "event": "start", "attempt": 2})
    sink({"investigation_id": "synthetic-run", "event": "tool", "attempt": 2})
    assert client.start_observation.call_args.kwargs["trace_context"] == {
        "trace_id": "1" * 32,
        "parent_span_id": "2" * 16,
    }


def test_langfuse_nests_and_deduplicates_specialist_tools():
    from unittest.mock import Mock

    from decisionops.agents.observability import LangfuseSink

    client = Mock()
    client.create_trace_id.return_value = "1" * 32
    client.start_observation.side_effect = [
        Mock(id="2" * 16),
        Mock(id="3" * 16),
        Mock(id="4" * 16),
        Mock(id="5" * 16),
    ]
    sink = LangfuseSink(client)
    start = {"investigation_id": "synthetic-run", "event": "start", "attempt": 2}
    tool = {**start, "event": "tool", "sequence": 3, "node": "order", "tool": "payment"}
    sink(start)
    sink(tool)
    sink(tool)
    root, _, branch, observation = client.start_observation.call_args_list
    assert root.kwargs["as_type"] == "chain"
    assert branch.kwargs["trace_context"]["parent_span_id"] == "2" * 16
    assert observation.kwargs["trace_context"]["parent_span_id"] == "4" * 16


def test_langfuse_endpoint_allow_list():
    from decisionops.agents.observability import allowed_endpoint

    assert allowed_endpoint("http://langfuse-web:3000")
    assert allowed_endpoint("http://127.0.0.1:8134")
    assert allowed_endpoint("https://cloud.langfuse.com")
    assert allowed_endpoint("https://us.cloud.langfuse.com")
    assert not allowed_endpoint("https://cloud.langfuse.com:444")
    assert not allowed_endpoint("https://cloud.langfuse.com.example.org")
    assert not allowed_endpoint("https://user@cloud.langfuse.com")
    assert allowed_endpoint("https://internal.example.org", allow_custom=True)
    assert not allowed_endpoint("http://internal.example.org", allow_custom=True)


def test_langfuse_mask_preserves_safe_text(monkeypatch):
    from decisionops.agents.observability import mask_payload

    monkeypatch.setenv("DEMO_MASK_VALUE", "internal-demo-secret")
    payload = {
        "Authorization": "Bearer synthetic-secret",
        "text": "Camille asks about #FR-10482. test@example.org, +33 1 23 45 67 89, "
        "10 rue de Paris, internal-demo-secret",
    }
    assert mask_payload(data=payload) == {
        "Authorization": "[redacted]",
        "text": "Camille asks about #FR-10482. [redacted], [redacted], [redacted], [redacted]",
    }
    monkeypatch.setenv("LANGFUSE_REDACT_FREE_TEXT", "1")
    assert mask_payload(data=payload) == "[redacted]"


def test_fake_run_exports_named_timed_work_and_root_result():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from decisionops.agents.observability import LangfuseSink, SafeTracer, traced_node, traced_work

    captured = {}

    def start(**attributes):
        span = Mock()
        span.id = str(len(captured))
        attributes["started"] = time.monotonic_ns()
        span.end.side_effect = lambda: attributes.update(ended=time.monotonic_ns())
        captured[attributes["name"]] = SimpleNamespace(span=span, attributes=attributes)
        return span

    client = Mock()
    client.start_observation.side_effect = start
    trace = SafeTracer(enabled=True, sink=LangfuseSink(client))
    root_input = {
        "case_id": "CASE-demo",
        "order_number": "#FR-10482",
        "claim_summary": "Missing parcel",
    }
    root_output = {
        "outcome": "proposed",
        "reason_code": "proposal_ready",
        "conditions_met": "7 of 7",
        "proposal_summary": "Replace tote",
    }
    trace.emit("fake-run", "start", attempt=1, input=root_input)
    with traced_node(trace, "fake-run", 1, "order"):
        with traced_work("tool", tool="payment"):
            time.sleep(0.01)
        with traced_work("model", model="ollama/local-test"):
            time.sleep(0.01)
    trace.emit("fake-run", "stop", attempt=1, output=root_output)
    assert trace.flush()
    root = captured["DecisionOps investigation"]
    assert root.span.update.call_args_list[0].kwargs == {"input": root_input}
    assert root.span.update.call_args_list[1].kwargs == {"output": root_output}
    for name in ("node: order", "Order specialist", "tool: payment", "model: ollama/local-test"):
        span = captured[name].attributes
        assert span["ended"] > span["started"]


def test_generation_model_id_survives_free_text_masking(monkeypatch):
    from unittest.mock import Mock

    from decisionops.agents.observability import LangfuseSink, SafeTracer

    monkeypatch.setenv("COMMERCE_LLM_MODEL", "qwen3:0.6b")
    monkeypatch.setenv("LANGFUSE_REDACT_FREE_TEXT", "1")
    client = Mock()
    trace = SafeTracer(enabled=True, sink=LangfuseSink(client))
    trace.emit("fake-run", "start", attempt=1, name="Copilot turn")
    trace.emit(
        "fake-run",
        "model",
        attempt=1,
        model="ollama/qwen3:0.6b",
        input="private prompt",
        output="private choice",
    )
    assert trace.flush()
    observation = client.start_observation.call_args.kwargs
    assert observation["model"] == "ollama/qwen3:0.6b"
    assert observation["name"] == "model: ollama/qwen3:0.6b"
    assert observation["input"] == observation["output"] == "[redacted]"

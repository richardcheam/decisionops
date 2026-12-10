from pathlib import Path

import pytest

from decisionops.llm.spend import RunSpend, SpendLimit, charge_nanos, model_catalog


def test_catalog_charges_and_resumable_spend_reservations(tmp_path):
    catalog = model_catalog(Path(__file__).resolve().parents[1] / "config/model_costs.toml")
    model = catalog["selection"]["vision_candidates"][0]
    assert charge_nanos(catalog, model, 1000, 1000) == {"input": 2_000_000, "output": 6_000_000}
    path = tmp_path / "budget.sqlite"
    spend = RunSpend(path, "0.01")
    spend.reserve("first", {"input": 8_000_000})
    resumed = RunSpend(path, "0.01")
    with pytest.raises(SpendLimit, match="already"):
        resumed.reserve("first", {"input": 8_000_000})
    with pytest.raises(SpendLimit, match="cap"):
        resumed.reserve("second", {"input": 3_000_000})
    resumed.settle("first", {"input": 7_000_000})
    resumed.reserve("second", {"input": 3_000_000})
    with pytest.raises(ValueError, match="different budget"):
        RunSpend(path, "0.02")


def test_bedrock_reserves_before_dispatch_and_reports_exact_model_and_cost(tmp_path):
    from langchain_core.messages import AIMessage

    from decisionops.agents.observability import SafeTracer
    from decisionops.llm.bedrock import BedrockEvidenceModel

    catalog = model_catalog(Path(__file__).resolve().parents[1] / "config/model_costs.toml")
    model = catalog["selection"]["vision_candidates"][0]
    spend = RunSpend(tmp_path / "budget.sqlite", "0.5")
    events = []
    calls = []

    class Transport:
        def invoke(self, messages):
            calls.append(messages)
            assert messages[0].content[1]["image_url"]["url"].startswith("data:image/png;base64,")
            return AIMessage(
                content='{"findings": []}',
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )

    tracer = SafeTracer(enabled=True, sink=events.append)
    adapter = BedrockEvidenceModel(
        model, catalog, spend, "image-one", transport=Transport(), tracer=tracer
    )
    from decisionops.agents.observability import traced_turn

    with traced_turn("Case insight", tracer=tracer):
        assert adapter.extract_image_json("Read evidence", {}, b"sample-png", {}) == {
            "findings": []
        }
    assert tracer.flush()
    # The call nests under the named turn: start, model start, model end, stop.
    events = [event for event in events if event["event"] == "model"]
    assert [event["phase"] for event in events] == ["start", "end"]
    assert events[1]["model"] == model
    assert events[1]["cost_nanos"] == {"input": 20_000, "output": 30_000}
    assert "base64" not in repr(events)
    with pytest.raises(SpendLimit, match="already"):
        adapter.extract_image_json("Read evidence", {}, b"sample-png", {})
    assert len(calls) == 1


def test_synthetic_evaluation_keeps_unparsable_response_and_settled_usage(tmp_path):
    from langchain_core.messages import AIMessage

    from decisionops.llm.bedrock import BedrockEvidenceModel

    catalog = model_catalog(Path(__file__).resolve().parents[1] / "config/model_costs.toml")
    model = catalog["selection"]["vision_candidates"][0]
    spend = RunSpend(tmp_path / "budget.sqlite", "0.5")
    broken = '{"findings": ['

    class Transport:
        def invoke(self, messages):
            return AIMessage(
                content=broken,
                response_metadata={"stopReason": "max_tokens"},
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )

    adapter = BedrockEvidenceModel(
        model, catalog, spend, "image-one", transport=Transport(), capture_raw=True
    )
    with pytest.raises(ValueError):
        adapter.extract_image_json("Read evidence", {}, b"sample-png", {})
    assert adapter.attempted
    assert adapter.raw_text == broken
    assert adapter.stop_reason == "max_tokens"
    assert adapter.latest_usage["output_tokens"] == 5
    assert adapter.latest_cost["output"] == 30_000

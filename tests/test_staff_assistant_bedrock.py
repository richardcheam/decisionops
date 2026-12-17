import json
from types import SimpleNamespace

from decisionops.llm.spend import RunSpend, model_catalog
from evals.copilot.staff_assistant import ROOT, BedrockTurn, fixture, run


def test_bedrock_turn_keeps_usage_and_does_not_repeat_paid_calls(tmp_path):
    row = next(fixture())
    catalog = model_catalog(ROOT / "config/model_costs.toml")
    ledger = RunSpend(tmp_path / "spend.sqlite", 2)
    replies = iter(
        [{"reads": [{"tool": "get_weekly_report"}]}, {"text": "8 delivered", "actions": []}]
    )
    dispatched = []

    def invoke(messages):
        dispatched.extend(messages)
        return SimpleNamespace(
            text=json.dumps(next(replies)),
            usage_metadata={"input_tokens": 30, "output_tokens": 12},
            response_metadata={"stopReason": "end_turn"},
        )

    model = catalog["selection"]["default_small"]
    transport = SimpleNamespace(invoke=invoke)
    turn = BedrockTurn(model, catalog, ledger, row["id"], transport)
    assert run(turn, row)["expected_fact_match"]
    assert len(dispatched) == 2
    assert [call["stage"] for call in turn.calls] == ["plan", "reply"]
    assert turn.calls[1]["raw_text"] == '{"text": "8 delivered", "actions": []}'
    assert turn.calls[1]["usage"] == {"input_tokens": 30, "output_tokens": 12}
    assert turn.calls[1]["cost_nanos"] == {"input": 1140, "output": 1824}
    repeated = BedrockTurn(model, catalog, ledger, row["id"], transport)
    assert run(repeated, row)["fallback"]
    assert len(dispatched) == 2
    assert repeated.calls[0]["error"] == "SpendLimit"


def test_provider_setup_failure_has_a_call_diagnostic(monkeypatch, tmp_path):
    import evals.copilot.staff_assistant as assistant

    def unavailable(*args, **kwargs):
        raise ValueError("Invalid provider configuration")

    monkeypatch.setattr(assistant, "BedrockEvidenceModel", unavailable)
    row = next(fixture())
    catalog = model_catalog(ROOT / "config/model_costs.toml")
    turn = BedrockTurn(
        catalog["selection"]["default_small"],
        catalog,
        RunSpend(tmp_path / "spend.sqlite", 2),
        row["id"],
    )
    assert run(turn, row)["fallback"]
    assert turn.calls[0]["error"] == "ValueError"
    assert not turn.calls[0]["attempted"]
    assert turn.calls[0]["usage"] is None

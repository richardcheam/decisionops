"""Model-free scope checks for the external simulator adapter."""

from pathlib import Path
from types import SimpleNamespace
import re

from evals.tau2.policy import YES, scope


def test_retail_scope_requires_owned_order_and_matching_current_status():
    db = SimpleNamespace(
        users={"a": SimpleNamespace(payment_methods={"a-card": object()}), "b": object()},
        orders={
            "paid": SimpleNamespace(
                user_id="a", status="delivered", items=[SimpleNamespace(item_id="shirt")]
            ),
            "new": SimpleNamespace(user_id="a", status="pending", items=[]),
        },
    )
    args = {"order_id": "paid", "item_ids": ["shirt"], "payment_method_id": "a-card"}
    assert scope(db, "return_delivered_order_items", args, "a", "")
    assert not scope(db, "return_delivered_order_items", args, "b", "")
    assert not scope(
        db, "return_delivered_order_items", {**args, "item_ids": ["shirt", "shirt"]}, "a", ""
    )
    assert not scope(db, "cancel_pending_order", {"order_id": "paid"}, "a", "")
    assert scope(
        db, "cancel_pending_order", {"order_id": "new", "reason": "ordered by mistake"}, "a", ""
    )
    assert not scope(
        db, "find_user_id_by_email", {"email": "buyer@example.test"}, None, "I already told you"
    )
    assert scope(
        db,
        "find_user_id_by_email",
        {"email": "buyer@example.test"},
        None,
        "Email: Buyer@example.test",
    )
    assert YES.fullmatch("Yes, I confirm.")
    assert YES.fullmatch("Yes, but cancel the other order.") is None


def test_scaffold_has_no_benchmark_task_or_order_references():
    root = Path(__file__).resolve().parents[1] / "evals/tau2"
    source = "\n".join((root / file).read_text() for file in ("policy.py", "scaffold.py"))
    assert not re.search(r"#W\d+|\btask_id\b|\bevaluation_criteria\b", source)


def test_budget_reserves_before_dispatch_and_rejects_unpriced_models(tmp_path):
    import pytest
    from decisionops.llm.spend import RunSpend, SpendLimit
    from evals.tau2.run import Meter

    calls = []

    def fixture(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))

    catalog = {
        "region": "eu-north-1",
        "tokens_per_unit": 1000000,
        "models": {"test": {"input": "1.00", "output": "1.00", "max_input_tokens": 4000}},
    }
    meter = Meter(
        fixture, RunSpend(tmp_path / "cap.sqlite", "0.005"), catalog, {"bedrock/test": "test"}
    )
    meter.simulation_key = "first"
    meter(model="bedrock/test")
    assert len(calls) == 1
    assert calls[0]["num_retries"] == 0
    assert calls[0]["max_tokens"] == 512
    assert meter.calls[0]["cost_nanos"] == {"input": 10000, "output": 5000}
    with pytest.raises(ValueError, match="authorized budget"):
        meter(model="other")
    with pytest.raises(SpendLimit):
        Meter(
            fixture, RunSpend(tmp_path / "small.sqlite", "0.001"), catalog, {"bedrock/test": "test"}
        )(model="bedrock/test")
    assert len(calls) == 1


def test_retail_consent_needs_the_exact_preceding_action():
    from evals.tau2.policy import exact_consent

    args = {"order_id": "#W123", "reason": "ordered by mistake"}
    proposal = "Please confirm: cancel order #W123 because it was ordered by mistake."
    assert exact_consent("cancel_pending_order", args, proposal, "Yes, please proceed. Thank you!")
    assert not exact_consent("cancel_pending_order", args, proposal, "Yes, but use another order.")
    assert not exact_consent("cancel_pending_order", args, proposal, "Yes, cancel #W999.")
    assert not exact_consent(
        "cancel_pending_order", args, proposal.replace("#W123", "#W999"), "Yes."
    )
    assert not exact_consent(
        "cancel_pending_order", args, proposal.replace("cancel", "exchange"), "Yes."
    )


def test_retail_login_tolerates_case_and_spacing_without_using_unstated_identity():
    db = SimpleNamespace(users={})
    args = {"email": "Buyer@example.test"}
    assert scope(db, "find_user_id_by_email", args, None, "Email: < BUYER @ example.test >.")
    assert not scope(db, "find_user_id_by_email", args, None, "notbuyer@example.test")

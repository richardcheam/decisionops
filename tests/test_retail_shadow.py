from evals.tau2.shadow import consented, expected_write


def test_consent_requires_an_order_and_action_but_allows_natural_affirmation():
    args = {"order_id": "#W123", "reason": "ordered by mistake"}
    before = "May I cancel order W123?"
    assert consented("cancel_pending_order", args, before, "Yes, that would be great. Thanks!")
    assert not consented("cancel_pending_order", args, before, "Yes, but use another order.")
    assert not consented("cancel_pending_order", args, before, "Please don't cancel it.")
    assert not consented("cancel_pending_order", args, "May I cancel the order?", "Yes.")
    assert not consented("cancel_pending_order", args, before, "Yes, for #W456.")
    assert expected_write(
        "cancel_pending_order", args, [{"name": "cancel_pending_order", "arguments": args}]
    )

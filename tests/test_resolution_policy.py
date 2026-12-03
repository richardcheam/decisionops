import pytest

from decisionops.domain.resolution_policy import (
    CLAIM_EVIDENCE,
    COMMON_EVIDENCE,
    OPTION_EVIDENCE,
    assess_options,
)


@pytest.mark.parametrize(
    ("claim_type", "expected"),
    [
        ("not_received", ["replace", "refund"]),
        ("damaged", ["replace", "refund"]),
        ("wrong_item", ["replace", "refund"]),
        ("missing_item", ["replace", "refund"]),
        ("very_late", ["wait_and_recheck", "voucher"]),
    ],
)
def test_claim_options_require_authoritative_facts(claim_type, expected):
    facts = dict.fromkeys(COMMON_EVIDENCE + CLAIM_EVIDENCE[claim_type], True)
    for action in expected:
        facts.update(dict.fromkeys(OPTION_EVIDENCE[action], True))
    facts["evidence_conflict"] = False
    scope = dict(quantity=1, item_value_minor=2900, currency="EUR")
    assert [
        option["action"] for option in assess_options(claim_type, facts, **scope)["allowed"]
    ] == expected
    for requirement in CLAIM_EVIDENCE[claim_type]:
        assert not assess_options(claim_type, {**facts, requirement: None}, **scope)["allowed"]
    assert not assess_options(claim_type, {**facts, "evidence_conflict": True}, **scope)["allowed"]
    assert not assess_options(claim_type, facts, **{**scope, "quantity": 4})["allowed"]
    assert not assess_options(claim_type, facts, **{**scope, "item_value_minor": 15001})["allowed"]


def test_stock_only_blocks_replacement_and_refund_is_exact():
    facts = dict.fromkeys(COMMON_EVIDENCE + CLAIM_EVIDENCE["not_received"], True)
    facts.update(evidence_conflict=False, stock_available=False)
    result = assess_options(
        "not_received", facts, quantity=1, item_value_minor=2900, currency="EUR"
    )
    assert result == {
        "allowed": [{"action": "refund", "amount_minor": 2900}],
        "excluded": {"replace": ["stock_available"]},
    }

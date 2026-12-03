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


def test_selected_resolution_is_bound_to_option_price_and_current_evidence():
    from decisionops.domain.eligibility import REQUIREMENTS
    from decisionops.domain.proposals import (
        build_resolution_proposal,
        check_proposal,
        document_hash,
    )

    assessment = {
        "read_tools": [{"requirement": key, "source_version": key} for key in REQUIREMENTS],
        "request": {"order_id": "ORD-demo", "shipment_id": "SHIP-demo", "items": {"tote": 1}},
        "policy_id": "demo-policy",
        "scope_reasons": [],
        "decision": {"status": "ineligible"},
    }
    evidence = {
        "claim_type": "not_received",
        "facts": {
            **dict.fromkeys(COMMON_EVIDENCE + CLAIM_EVIDENCE["not_received"], True),
            "evidence_conflict": False,
            "stock_available": True,
        },
        "quantity": 1,
        "item_value_minor": 2900,
        "currency": "EUR",
        "evidence_versions": {"order": "current"},
    }
    refund = build_resolution_proposal(assessment, evidence, "refund")
    replacement = build_resolution_proposal(assessment, evidence, "replace")
    assert document_hash(refund) != document_hash(replacement)
    assert build_resolution_proposal(assessment, evidence, "voucher") is None
    assert check_proposal(refund, assessment)["status"] == "requires_reinvestigation"
    assert check_proposal(refund, assessment, eligibility=evidence)["status"] == "valid_for_review"
    for change in ({"item_value_minor": 3000}, {"evidence_versions": {"order": "changed"}}):
        assert (
            check_proposal(refund, assessment, eligibility={**evidence, **change})["status"]
            == "requires_reinvestigation"
        )


def test_model_ranking_preserves_terms_and_rejects_unavailable_or_duplicate_options():
    from decisionops.domain.resolution_ranking import rank_options

    options = [{"action": "replace"}, {"action": "refund", "amount_minor": 2900}]
    baseline = rank_options(options)

    def fake(*args, **kwargs):
        return {
            "ranking": [
                {"action": "refund", "reason": "Payment supports a refund."},
                {"action": "replace", "reason": "Stock is available."},
            ]
        }

    ranked = rank_options(options, fake)
    assert ranked[0] == {
        "action": "refund",
        "amount_minor": 2900,
        "reason": "Payment supports a refund.",
    }
    for action in ("voucher", "replace"):
        assert (
            rank_options(
                options,
                lambda *_, **__: {
                    "ranking": [
                        {"action": action, "reason": "First"},
                        {"action": "replace", "reason": "Second"},
                    ]
                },
            )
            == baseline
        )

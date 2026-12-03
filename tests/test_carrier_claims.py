import pytest

from decisionops.domain.carrier_claims import file_simulated_claim


@pytest.mark.parametrize(
    ("confirmed", "status", "recovered"),
    [(True, "accepted", 2900), (False, "rejected", 0), (None, "needs_information", 0)],
)
def test_simulated_receipt_is_stable_and_only_acceptance_recovers_money(
    confirmed, status, recovered
):
    args = {
        "claim_type": "loss",
        "amount_minor": 2900,
        "currency": "EUR",
        "carrier_confirmed": confirmed,
    }
    receipt = file_simulated_claim("CLAIM-example", **args)
    assert receipt == file_simulated_claim("CLAIM-example", **args)
    assert receipt["status"] == status
    assert receipt["recovered_minor"] == recovered


def test_invalid_amount_cannot_produce_a_receipt():
    with pytest.raises(ValueError, match="positive"):
        file_simulated_claim(
            "CLAIM-example",
            claim_type="loss",
            amount_minor=-1,
            currency="EUR",
            carrier_confirmed=True,
        )

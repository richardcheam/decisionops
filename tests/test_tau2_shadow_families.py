from evals.tau2.shadow_report import family_counts, reporting_allowed


def test_gate_families_keep_their_own_denominators():
    rows = [
        {
            "id": "test",
            "writes": [
                {"expected": True, "shadow": {"reasons": ["consent_unverified", "wrong_user"]}},
                {"expected": True, "shadow": {"reasons": ["consent_unverified"]}},
                {"expected": False, "shadow": {"reasons": ["wrong_status"]}},
                {"expected": False, "shadow": {"reasons": []}},
            ],
        }
    ]
    assert family_counts(rows, "structural") == {
        "off_reference": (1, 2),
        "expected": (1, 2),
        "all": (2, 4),
    }
    assert family_counts(rows, "consent") == {
        "off_reference": (0, 2),
        "expected": (2, 2),
        "all": (2, 4),
    }
    assert not reporting_allowed(rows)
    assert not reporting_allowed([])
    rows[0]["writes"][0]["shadow"]["reasons"].remove("wrong_user")
    assert reporting_allowed(rows)

from decisionops.chat.actions import is_help_request
from decisionops.chat.calibration import admit, signal


def test_router_confidence_only_controls_abstention():
    assert is_help_request("Who are you?")
    assert not is_help_request("Hi, where is my parcel?")
    assert signal("status", "status") == "agree"
    assert signal("investigate", "status") == "disagree"
    estimates = {"agree": 0.9, "disagree": 0.3}
    assert admit("status", "status", estimates, 0.7) == "status"
    assert admit("investigate", "status", estimates, 0.7) == "clarify"
    assert admit(None, "status", estimates, 0.7) == "clarify"


def test_isotonic_confidence_pools_inverted_development_bins():
    from evals.router_metrics import fit

    rows = [
        {"predicted": "overdue", "expected": "overdue", "signal": "disagree"},
        {"predicted": "overdue", "expected": "status", "signal": "agree"},
    ]
    assert fit(rows) == {"invalid": 0.0, "disagree": 0.5, "agree": 0.5}

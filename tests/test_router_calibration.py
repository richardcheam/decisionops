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

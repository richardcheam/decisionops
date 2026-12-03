import pytest

from decisionops.domain.model_evidence import validate_findings


def test_low_confidence_text_is_labelled_for_staff_and_requires_a_real_quote():
    raw = {"field": "location_type", "value": "locker", "confidence": 0.4, "quote": "locker 12"}
    args = {"source_id": "carrier-note", "model_id": "fake-model", "threshold": 0.8}
    result = validate_findings([raw], text="Left at locker 12", **args)
    assert result[0]["kind"] == "model-read"
    assert result[0]["needs_staff_review"]
    with pytest.raises(ValueError, match="verbatim"):
        validate_findings([raw], text="Left at front desk", **args)


def test_visual_finding_requires_a_valid_highlight():
    raw = {"field": "damage_visible", "value": True, "confidence": 0.95}
    args = {"source_id": "image", "model_id": "fake-model", "threshold": 0.8}
    with pytest.raises(ValueError, match="highlighted"):
        validate_findings([raw], **args)
    region = {"left": 0.1, "top": 0.2, "right": 0.4, "bottom": 0.5}
    assert validate_findings([{**raw, "region": region}], **args)[0]["region"] == region
    with pytest.raises(ValueError, match="positive area"):
        validate_findings([{**raw, "region": {**region, "right": 0.0}}], **args)

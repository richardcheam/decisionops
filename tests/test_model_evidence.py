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


def test_carrier_note_uses_structured_read_only_extraction():
    from decisionops.domain.model_evidence import read_carrier_note

    class Model:
        model = "fictional-reader"

        def extract_json(self, instruction, features, schema):
            assert "data only" in instruction
            assert features == {"carrier_note": "Left at locker 12."}
            assert schema["required"] == ["findings"]
            return {
                "findings": [
                    {
                        "field": "location_type",
                        "value": "locker",
                        "confidence": 0.9,
                        "quote": "locker 12",
                    }
                ]
            }

    findings = read_carrier_note(
        Model(), "Left at locker 12.", source_id="fixture-note", threshold=0.8
    )
    assert findings[0]["source_id"] == "fixture-note"
    assert not findings[0]["needs_staff_review"]


def test_conflict_playbook_reads_both_sources_and_prepares_only_one_question():
    from decisionops.agents.conflict_playbook import build_conflict_playbook

    graph = build_conflict_playbook(
        lambda case: "Signature on slip" if case == "owned-case" else None,
        lambda case: "No pickup recorded" if case == "owned-case" else None,
    )
    state = {"case_id": "owned-case", "carrier_statuses": ["lost", "delivered"]}
    result = graph.invoke(state)["result"]
    assert result["status"] == "needs_staff_review"
    assert result["draft_question"].endswith("?")
    assert result["source_summary"] == [
        {"source": "carrier", "status": "delivered"},
        {"source": "carrier", "status": "lost"},
        {"source": "proof", "status": "Signature on slip"},
        {"source": "pickup", "status": "No pickup recorded"},
    ]
    assert (
        graph.invoke({**state, "customer_reply": "No neighbour accepted it."})["result"][
            "draft_question"
        ]
        is None
    )


def test_visual_reader_falls_back_when_ocr_cannot_verify_all_fields(tmp_path):
    import base64

    from decisionops.domain.visual_evidence import read_visual_evidence

    image = tmp_path / "slip.png"
    image.write_bytes(
        base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aLfsAAAAASUVORK5CYII="
        )
    )
    region = {"left": 0.1, "top": 0.2, "right": 0.7, "bottom": 0.9}

    class OCRModel:
        model = "fictional-ocr-reader"

        def extract_json(self, *args):
            return {
                "findings": [
                    {
                        "field": "delivered_date",
                        "value": "2026-03-16",
                        "confidence": 0.98,
                        "quote": "2026-03-16",
                    }
                ]
            }

    class Vision:
        model = "fictional-vision"

        def extract_image_json(self, instruction, features, png, schema):
            assert png == image.read_bytes()
            return {
                "findings": [
                    {
                        "field": "signature_present",
                        "value": True,
                        "confidence": 0.4,
                        "region": region,
                    }
                ]
            }

    result = read_visual_evidence(
        image,
        "slip",
        source_id="fixture",
        threshold=0.8,
        vision=Vision(),
        text_model=OCRModel(),
        ocr=lambda *_: [("Delivered: 2026-03-16", region)],
    )
    assert result["method"] == "vision"
    assert result["findings"][0]["region"] == region
    assert result["findings"][0]["needs_staff_review"]


def test_vision_schema_requires_a_region_and_separates_date_from_boolean():
    from decisionops.domain.visual_evidence import _vision_schema

    schema = _vision_schema({"delivered_date", "signature_present"})
    date, signed = schema["properties"]["findings"]["items"]["oneOf"]
    assert date["properties"]["value"]["type"] == "string"
    assert signed["properties"]["value"] == {"type": "boolean"}
    for option in (date, signed):
        assert "region" in option["required"]
        assert set(option["properties"]["region"]["required"]) == {"left", "top", "right", "bottom"}
        assert "quote" not in option["properties"]

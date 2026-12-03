"""Validate explicitly sourced model findings before storing them as evidence."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ImageRegion(BaseModel):
    """Normalized image coordinates in the range [0, 1]."""

    model_config = ConfigDict(extra="forbid", strict=True)
    left: Annotated[float, Field(ge=0, le=1)]
    top: Annotated[float, Field(ge=0, le=1)]
    right: Annotated[float, Field(ge=0, le=1)]
    bottom: Annotated[float, Field(ge=0, le=1)]

    @model_validator(mode="after")
    def has_area(self):
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("A highlighted region must have positive area")
        return self


class ModelFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    field: Literal[
        "delivered_to",
        "signature_present",
        "location_type",
        "problem_stated",
        "delivered_date",
        "address_match",
        "damage_visible",
        "item_match",
    ]
    value: Annotated[str, Field(min_length=1, max_length=240)] | bool
    confidence: Annotated[float, Field(ge=0, le=1)]
    quote: Annotated[str, Field(min_length=1, max_length=320)] | None = None
    region: ImageRegion | None = None

    @model_validator(mode="after")
    def field_type(self):
        boolean_fields = {"signature_present", "address_match", "damage_visible", "item_match"}
        if (self.field in boolean_fields) != isinstance(self.value, bool):
            raise ValueError("Finding value does not match the field type")
        return self


def validate_findings(payload, *, source_id, model_id, threshold, text=None):
    """Require a verbatim source quote or an image region for every finding."""
    if type(threshold) not in (int, float) or not 0 < threshold <= 1:
        raise ValueError("A confidence threshold in (0, 1] is required")
    if not isinstance(payload, list) or len(payload) > 8:
        raise ValueError("Expected up to eight labelled findings")
    fields = set()
    records = []
    for raw in payload:
        finding = ModelFinding.model_validate(raw)
        if finding.field in fields:
            raise ValueError("Duplicate finding for the same field")
        fields.add(finding.field)
        if text is not None:
            if finding.quote is None or finding.quote not in text or finding.region is not None:
                raise ValueError("A text finding requires a verbatim source quote")
        elif finding.region is None:
            raise ValueError("A visual finding requires a highlighted image region")
        records.append(
            {
                **finding.model_dump(exclude_none=True),
                "kind": "model-read",
                "source_id": source_id,
                "model_id": model_id,
                "needs_staff_review": finding.confidence < threshold,
            }
        )
    return records

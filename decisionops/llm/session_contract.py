"""Validation for archived session bindings and strict adapter JSON."""

from dataclasses import dataclass
import json
import re

PROTOCOL = "commerce-adaptive-session/v1"
FAKE_BEHAVIORS = (
    "normal",
    "malformed",
    "truncated",
    "wrong-session",
    "wrong-request",
    "frame-overflow",
    "stderr-overflow",
    "both-overflow",
    "cumulative",
    "preload-timeout",
    "decision-timeout",
    "descendants",
    "preload-error",
    "decision-error",
    "slow-preload",
    "exit-surplus",
    "exit-stderr-overflow",
)


@dataclass(frozen=True)
class Config:
    family: str
    revision: str
    behavior: str = "normal"
    slot_ms: int = 30000
    preload_ms: int = 120000
    version: str = PROTOCOL

    def __post_init__(self):
        if self.version != PROTOCOL or self.family not in ("fake", "laya", "gliclass"):
            raise ValueError("Invalid session family/version")
        simulated = self.family == "fake"
        revision_ok = (
            self.revision == "fake-v1" if simulated else re.fullmatch("[0-9a-f]{40}", self.revision)
        )
        if not revision_ok:
            raise ValueError("Invalid recorded checkpoint revision")
        if self.behavior not in (FAKE_BEHAVIORS if simulated else ("normal",)):
            raise ValueError("Invalid fake behavior")
        if (
            type(self.slot_ms) is not int
            or not 1 <= self.slot_ms <= 30000
            or type(self.preload_ms) is not int
            or not 1 <= self.preload_ms <= 120000
        ):
            raise ValueError("Invalid phase caps")


def strict_json(data):
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError("Duplicate JSON key")
            result[k] = v
        return result

    def bad(value):
        raise ValueError("Nonfinite JSON")

    return json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=bad)

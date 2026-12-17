"""Prespecified policy boundary and ambiguous carrier challenge cases."""

import json
from hashlib import sha256
from pathlib import Path

from evals.resolution.generate import DEFAULT, CLAIMS
from evals.oracle import expected

ROOT = Path(__file__).resolve().parents[2]
FROZEN = ROOT / "data/commerce/cascade-challenge-v1.jsonl"


def scenarios():
    for claim in ("not_received", "damaged", "wrong_item"):
        for name, price, conflict in (
            ("below", 14999, False),
            ("at", 15000, False),
            ("above", 15001, False),
            ("conflict", 14999, True),
            ("multiple", 6700, False),
        ):
            setup = {
                **DEFAULT,
                "claim": claim,
                "carrier": "conflict" if conflict else CLAIMS[claim],
                "unit_price_minor": price,
            }
            gold = expected(setup)
            if name == "above":
                gold.update(
                    state="review", reason="value_outside_policy", allowed=[], preferred=None
                )
            yield {
                "id": f"challenge-{claim}-{name}",
                "setup": setup,
                "expected": gold,
                "scenario": name,
            }


def freeze():
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in scenarios()).encode()


def load():
    data = FROZEN.read_bytes()
    if data != freeze():
        raise ValueError("Frozen challenge cases changed")
    return [json.loads(line) for line in data.splitlines()], sha256(data).hexdigest()


if __name__ == "__main__":
    FROZEN.write_bytes(freeze())

"""Freeze the confirmatory held-out set (v4): about 400 fresh claims, built exactly like v3 with a new seed.

280 text claims and 120 with a fictional image, half abusive, stratified by case type and abuse type. Evidence goes to
``heldout.jsonl`` and ``images/``; labels and hidden facts go to ``heldout-labels.jsonl``. Development for the confirmatory run
is the v3 development split.
"""

from functools import partial
from pathlib import Path

from evals.abuse import generate_v3

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "data/commerce/claim-abuse-v4"
SEED = 562031
SPLITS = {"heldout": (280, 120)}

load = partial(generate_v3.load, root=DIRECTORY)


def freeze():
    generate_v3.freeze(DIRECTORY, SEED, SPLITS)


if __name__ == "__main__":
    freeze()

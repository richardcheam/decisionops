"""Synthetic extraction for a real browser, API and PostgreSQL test."""

import os

from decisionops.api.app import create_app


def app():
    os.environ["COMMERCE_ORIGINS"] = os.environ["COMMERCE_WEB_URL"]

    def extract(text):
        return {
            "claim_type": {"value": "not_received", "quote": text, "confidence": 0.95},
            "language": {"value": "en", "quote": text, "confidence": 0.95},
        }

    return create_app(intake_extractor=extract)

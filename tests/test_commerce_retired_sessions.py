"""Archived session records can still be read, but cannot start new work."""

import unittest
from importlib.util import find_spec
from unittest.mock import patch


@unittest.skipUnless(find_spec("sqlalchemy"), "SQLAlchemy is required")
class RetiredSessionTests(unittest.TestCase):
    def test_retired_session_is_rejected_before_case_or_job_writes(self):
        from decisionops.agents import runs as investigations

        historical = {"family": "fake", "revision": "fake-v1"}
        with patch.object(
            investigations, "transaction", side_effect=AssertionError("opened transaction")
        ):
            with self.assertRaisesRegex(ValueError, "Model sessions have been retired"):
                investigations.start(
                    None, "case-1", "Lost parcel", scheduled=True, session=historical
                )

    def test_decodes_an_archived_session_decision_request(self):
        from datetime import UTC, datetime
        from decisionops.agents.accounting import request_from

        binding = {
            "config": {
                "family": "gliclass",
                "revision": "d" * 40,
                "behavior": "normal",
                "slot_ms": 30000,
                "preload_ms": 120000,
                "version": "commerce-adaptive-session/v1",
            },
            "session_id": "ASES-1",
        }
        saved = {
            "id": "AREC-1",
            "deadline": datetime(2026, 9, 1, tzinfo=UTC),
            "request": {
                "run_id": "ARUN-1",
                "generation": 2,
                "case_revision": 5,
                "context_version": 1,
                "task": "choose_investigation_action/v1",
                "max_runtime_ms": 20000,
                "configuration": {"mode": "fixed", "session": binding},
                "features": {
                    "report": "Lost parcel",
                    "observations": {},
                    "allowed_actions": [{"kind": "read", "tool": "order_manifest"}],
                    "attempted_tools": [],
                    "remaining_budgets": {},
                    "rejections": [],
                },
            },
        }

        request = request_from(saved)

        self.assertEqual(request.record()["configuration"]["session"], binding)

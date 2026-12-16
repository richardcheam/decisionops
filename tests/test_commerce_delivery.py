"""Real PostgreSQL delivery ingestion, reporting, queue and migration checks."""

from datetime import datetime, timedelta, timezone
import os
import importlib.util
from pathlib import Path
import unittest
import uuid

NOW = datetime(2026, 11, 11, 12, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("sqlalchemy"), "Requires Commerce SQL profile")
class ParisWeekTests(unittest.TestCase):
    def test_local_monday_starts_sunday_utc_and_handles_dst(self):
        from decisionops.store.delivery import week_bounds

        start, end = week_bounds(datetime(2026, 10, 25, 23, 30, tzinfo=timezone.utc))
        self.assertEqual(start.isoformat(), "2026-10-26T00:00:00+01:00")
        self.assertEqual(end.isoformat(), "2026-11-02T00:00:00+01:00")
        start, end = week_bounds(datetime(2026, 3, 25, 12, tzinfo=timezone.utc))
        self.assertEqual(
            (end.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds(),
            167 * 3600,
        )


@unittest.skipUnless(
    os.environ.get("COMMERCE_TEST_DATABASE_URL"), "PostgreSQL integration is opt-in"
)
class DeliveryTests(unittest.TestCase):
    def setUp(self):
        from alembic import command
        from alembic.config import Config
        from sqlalchemy.engine import make_url
        from decisionops.store.database import database_engine

        self.admin = database_engine(os.environ["COMMERCE_TEST_DATABASE_URL"])
        self.schema = "delivery_test_" + uuid.uuid4().hex
        with self.admin.begin() as c:
            c.exec_driver_sql(f'CREATE SCHEMA "{self.schema}"')
        self.addCleanup(self.cleanup)
        self.engine = database_engine(
            make_url(os.environ["COMMERCE_TEST_DATABASE_URL"]).update_query_dict(
                {"options": "-csearch_path=" + self.schema}
            )
        )
        self.config = Config(str(ROOT / "alembic.ini"))
        with self.engine.begin() as c:
            self.config.attributes["connection"] = c
            command.upgrade(self.config, "head")

    def cleanup(self):
        self.engine.dispose()
        with self.admin.begin() as c:
            c.exec_driver_sql(f'DROP SCHEMA "{self.schema}" CASCADE')
        self.admin.dispose()

    def seeded(self):
        from decisionops.store.delivery_seed import seed

        return seed(self.engine, NOW)

    def test_policy_shadow_human_pair_and_explicit_delayed_confirmation(self):
        import sqlalchemy as sa

        from decisionops.domain.cases import investigate_case, open_case, review_case
        from decisionops.domain.read_tools import AssessmentRequest
        from decisionops.store import schema as db
        from decisionops.store.approval_automation import advance, cancel_approval
        from decisionops.store.approval_settings import DEFAULT_RULES, save, shadow_report

        self.seeded()
        with self.engine.begin() as c:
            store = c.scalar(sa.select(db.orders.c.store_id).where(db.orders.c.id == "LYON"))
            shadow = save(c, store, "manager", "shadow", DEFAULT_RULES, 0)
            case = open_case(c, AssessmentRequest("LYON", "PARCEL-LYON", {"canvas-tote": 1}), NOW)
            case = investigate_case(c, case["id"], NOW)
            proposal = case["proposal"]
            review_case(
                c,
                case["id"],
                case["generation"],
                proposal["id"],
                proposal["content_hash"],
                "approve",
                NOW,
                actor="manager",
                reason="Verified carrier loss",
            )
            dashboard = shadow_report(c, store)
            self.assertEqual(dashboard["statistics"]["agreed"], 1)
            self.assertEqual(dashboard["observations"][0]["human_reason"], "Verified carrier loss")
            with self.assertRaises(ValueError):  # one reviewed case is fewer than the minimum
                save(c, store, "manager", "on", DEFAULT_RULES, shadow["version"])
            save(
                c,
                store,
                "manager",
                "on",
                DEFAULT_RULES,
                shadow["version"],
                override_reason="Isolated fictional acceptance run",
            )
            updated = investigate_case(c, case["id"], NOW)
            self.assertEqual(updated["status"], "awaiting_review")
            self.assertEqual(advance(c, store, NOW)["decision"], "approve")
            self.assertIsNone(advance(c, store, NOW))
            self.assertEqual(c.scalar(sa.select(sa.func.count()).select_from(db.reservations)), 0)
            # A staff recheck may replace the active approval before the old
            # timer expires. Undo must select the current exact approval.
            investigate_case(c, case["id"], NOW)
            self.assertEqual(advance(c, store, NOW)["decision"], "approve")
            cancel_approval(
                c, store, case["id"], "investigator", now=NOW, override_code="customer_context"
            )
            cancelled = advance(c, store, NOW + timedelta(minutes=10))
            self.assertEqual(cancelled["event"], "policy_approval_cancelled")
            self.assertIsNone(advance(c, store, NOW + timedelta(minutes=10)))
            self.assertEqual(c.scalar(sa.select(sa.func.count()).select_from(db.reservations)), 0)
            investigate_case(c, case["id"], NOW)
            self.assertEqual(advance(c, store, NOW)["decision"], "approve")
            later = NOW + timedelta(minutes=10)
            self.assertEqual(advance(c, store, later)["status"], "confirmed")
            self.assertIsNone(advance(c, store, later))
            self.assertEqual(c.scalar(sa.select(sa.func.count()).select_from(db.reservations)), 1)
            self.assertEqual(c.scalar(sa.select(sa.func.count()).select_from(db.operations)), 1)
            audit = list(
                c.execute(
                    sa.select(db.case_events.c.kind, db.case_events.c.details)
                    .where(db.case_events.c.case_id == case["id"])
                    .order_by(db.case_events.c.sequence)
                )
            )
            self.assertEqual(
                [kind for kind, _ in audit if kind.startswith("policy_")],
                [
                    "policy_approval_pending",
                    "policy_approval_pending",
                    "policy_approval_cancelled",
                    "policy_approval_cancelled",
                    "policy_approval_pending",
                    "policy_confirmation",
                ],
            )
            self.assertEqual(audit[-1][1]["actor"], "policy:2")

    def test_bound_refund_requires_approval_and_records_one_effect(self):
        import sqlalchemy as sa

        from decisionops.domain.cases import investigate_case, open_case, review_case
        from decisionops.domain.execution import execute, reconcile
        from decisionops.domain.read_tools import AssessmentRequest
        from decisionops.store import schema as db

        self.seeded()
        with self.engine.begin() as c:
            case = open_case(c, AssessmentRequest("LYON", "PARCEL-LYON", {"canvas-tote": 1}), NOW)
            case = investigate_case(c, case["id"], NOW, resolution_action="refund")
            document = case["proposal"]
            self.assertEqual(
                document["document"]["resolution"], {"action": "refund", "amount_minor": 2900}
            )
            with self.assertRaisesRegex(ValueError, "requires an active staff approval"):
                execute(c, case["id"], "OP-unapproved", NOW)
            case = review_case(
                c,
                case["id"],
                case["generation"],
                document["id"],
                document["content_hash"],
                "approve",
                NOW,
            )
            self.assertEqual(
                c.scalar(sa.select(sa.func.count()).select_from(db.refund_receipts)), 0
            )
            operation_id = case["approval"]["operation_id"]
            first = execute(c, case["id"], operation_id, NOW)
            self.assertEqual(first["status"], "verified")
            self.assertEqual(execute(c, case["id"], operation_id, NOW), first)
            self.assertEqual(
                c.scalar(sa.select(sa.func.count()).select_from(db.refund_receipts)), 1
            )
            self.assertEqual(c.scalar(sa.select(sa.func.count()).select_from(db.reservations)), 0)
        with self.engine.connect() as c:
            c.exec_driver_sql("SET TRANSACTION READ ONLY")
            self.assertEqual(reconcile(c, operation_id), first)

    def test_delivered_damage_requires_verified_photo_and_revokes_old_approval(self):
        from decisionops.domain.cases import (
            investigate_case,
            open_case,
            review_case,
            verify_resolution_claim,
        )
        from decisionops.domain.execution import execute
        from decisionops.domain.read_tools import AssessmentRequest

        self.seeded()
        with self.engine.begin() as c:
            case = open_case(
                c, AssessmentRequest("NONRECEIPT", "PARCEL-NONRECEIPT", {"canvas-tote": 1}), NOW
            )
            with self.assertRaisesRegex(ValueError, "photo"):
                verify_resolution_claim(c, case["id"], "damaged", "reviewer")
            with self.assertRaisesRegex(ValueError, "not permitted"):
                investigate_case(c, case["id"], NOW, resolution_action="refund")
            verify_resolution_claim(
                c, case["id"], "damaged", "reviewer", photo_reference="fixture-photo"
            )
            proposed = investigate_case(c, case["id"], NOW, resolution_action="refund")
            proposal = proposed["proposal"]
            self.assertEqual(proposal["document"]["claim_type"], "damaged")
            approved = review_case(
                c,
                case["id"],
                proposed["generation"],
                proposal["id"],
                proposal["content_hash"],
                "approve",
                NOW,
            )
            self.assertEqual(approved["status"], "approved")
            verify_resolution_claim(c, case["id"], "wrong_item", "reviewer")
            with self.assertRaisesRegex(ValueError, "requires an active staff approval"):
                execute(c, case["id"], approved["approval"]["operation_id"], NOW)

    def test_late_wait_and_voucher_have_separate_verified_effects(self):
        import sqlalchemy as sa

        from decisionops.domain.cases import investigate_case, open_case, review_case
        from decisionops.domain.execution import execute
        from decisionops.domain.jobs import run_due_carrier_recheck
        from decisionops.domain.read_tools import AssessmentRequest
        from decisionops.store import schema as db

        self.seeded()
        for action in ("voucher", "wait_and_recheck"):
            with self.subTest(action=action), self.engine.connect() as c, c.begin() as tx:
                case = open_case(
                    c, AssessmentRequest("OVERDUE", "PARCEL-OVERDUE", {"canvas-tote": 1}), NOW
                )
                prepared = investigate_case(c, case["id"], NOW, resolution_action=action)
                proposal = prepared["proposal"]
                approved = review_case(
                    c,
                    case["id"],
                    prepared["generation"],
                    proposal["id"],
                    proposal["content_hash"],
                    "approve",
                    NOW,
                )
                self.assertEqual(
                    c.scalar(sa.select(sa.func.count()).select_from(db.resolution_followups)), 0
                )
                operation = approved["approval"]["operation_id"]
                result = execute(c, case["id"], operation, NOW)
                self.assertEqual(result["status"], "verified")
                self.assertEqual(result["resolution"]["action"], action)
                self.assertEqual(execute(c, case["id"], operation, NOW), result)
                self.assertEqual(
                    c.scalar(sa.select(sa.func.count()).select_from(db.resolution_followups)), 1
                )
                if action == "voucher":
                    self.assertEqual(result["resolution"]["amount_minor"], 500)
                    self.assertTrue(result["resolution"]["voucher_code"].startswith("MP-"))
                else:
                    self.assertEqual(
                        result["resolution"]["due_at"], (NOW + timedelta(days=1)).isoformat()
                    )
                    self.assertIsNone(run_due_carrier_recheck(c, NOW))
                    self.assertEqual(
                        run_due_carrier_recheck(c, NOW + timedelta(days=1))["event"],
                        "carrier_recheck_completed",
                    )
                    self.assertIsNone(run_due_carrier_recheck(c, NOW + timedelta(days=1)))
                tx.rollback()

    def test_staff_policy_citation_explains_manual_check_without_changing_proposal(self):
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from decisionops.api.app import create_app
        from decisionops.domain.cases import investigate_case, open_case
        from decisionops.domain.read_tools import AssessmentRequest
        from decisionops.store.delivery_seed import seed

        current = datetime.now(timezone.utc)
        seed(self.engine, current)
        credentials = ("staff", "fictional-test-password")
        for quantity, expected_section in ((1, "3.1"), (11, "3.2")):
            with self.engine.begin() as c:
                case = open_case(
                    c, AssessmentRequest("LYON", "PARCEL-LYON", {"canvas-tote": quantity}), current
                )
                with patch(
                    "decisionops.store.policy_citations.search",
                    side_effect=AssertionError("Approval path called citation retrieval"),
                ):
                    checked = investigate_case(c, case["id"], current)
            path = "/api/cases/" + case["id"]
            with TestClient(
                create_app(self.engine, username=credentials[0], password=credentials[1])
            ) as client:
                result = client.get(path, auth=credentials)
                self.assertEqual(result.status_code, 200, result.text)
                detail = result.json()
                self.assertEqual(detail["status"], checked["status"])
                self.assertEqual(
                    detail["proposal"] and detail["proposal"]["content_hash"],
                    checked["proposal"] and checked["proposal"]["content_hash"],
                )
                self.assertEqual(detail["assessment"]["facts"]["policy_permits"], quantity == 1)
                self.assertIsNone(detail["approval"])
                self.assertIsNone(detail["operation"])
                citation = detail["policy_check"]["citation"]
                self.assertEqual(citation["section"], expected_section)
                self.assertEqual(client.get(citation["href"]).status_code, 401)
                source = client.get(citation["href"], auth=credentials)
                self.assertEqual(source.status_code, 200, source.text)
                self.assertIn(citation["text"], source.text)
                self.assertEqual(
                    client.get("/api/policies/unknown/3.1", auth=credentials).status_code, 404
                )

    def test_staff_resolution_api_requires_auth_and_current_generation(self):
        from fastapi.testclient import TestClient

        from decisionops.api.app import create_app
        from decisionops.domain.cases import open_case
        from decisionops.domain.read_tools import AssessmentRequest
        from decisionops.store.delivery_seed import seed

        current = datetime.now(timezone.utc)
        seed(self.engine, current)
        with self.engine.begin() as c:
            case = open_case(
                c, AssessmentRequest("LYON", "PARCEL-LYON", {"canvas-tote": 1}), current
            )
        path = "/api/cases/" + case["id"]
        credentials = ("staff", "fictional-test-password")
        with TestClient(
            create_app(self.engine, username=credentials[0], password=credentials[1])
        ) as client:
            self.assertEqual(client.get(path + "/resolution-options").status_code, 401)
            options = client.get(path + "/resolution-options", auth=credentials)
            self.assertEqual(options.status_code, 200, options.text)
            self.assertEqual(
                [option["action"] for option in options.json()["options"]], ["replace", "refund"]
            )
            chosen = client.post(
                path + "/resolution-proposal",
                auth=credentials,
                json={"generation": case["generation"], "action": "refund"},
            )
            self.assertEqual(chosen.status_code, 200, chosen.text)
            self.assertEqual(chosen.json()["proposal"]["document"]["action"], "refund")
            self.assertEqual(
                client.post(
                    path + "/resolution-proposal",
                    auth=credentials,
                    json={"generation": case["generation"], "action": "replace"},
                ).status_code,
                409,
            )

    def test_resolution_demo_examples_stay_visible_and_notify_customers(self):
        import sqlalchemy as sa

        from decisionops.domain.cases import investigate_case, review_case
        from decisionops.domain.execution import execute
        from decisionops.store import schema as db
        from decisionops.store.delivery import queue, scan
        from decisionops.store.portfolio_seed import seed
        from decisionops.store.resolution_seed import EXAMPLES, seed_resolution_cases

        now = datetime.now(timezone.utc)
        seed(self.engine, now)
        with self.engine.begin() as c:
            cases = seed_resolution_cases(c)
            self.assertEqual(len(set(cases)), 8)
            self.assertEqual(seed_resolution_cases(c), cases)
            scan(c, "demo-store", now)
            self.assertTrue(set(cases) <= {row["case_id"] for row in queue(c, "demo-store", now)})
            for index, (case_id, claim) in enumerate(zip(cases, EXAMPLES, strict=True)):
                action = (
                    ("voucher", "wait_and_recheck")[index % 2]
                    if claim == "very_late"
                    else ("refund", "replace")[index % 2]
                )
                prepared = investigate_case(c, case_id, now, resolution_action=action)
                proposal = prepared["proposal"]
                self.assertEqual(proposal["document"]["claim_type"], claim)
                approved = review_case(
                    c,
                    case_id,
                    prepared["generation"],
                    proposal["id"],
                    proposal["content_hash"],
                    "approve",
                    now,
                )
                outcome = execute(c, case_id, approved["approval"]["operation_id"], now)
                self.assertEqual(outcome["status"], "verified")
                from decisionops.chat.customer import case as customer_case

                owner = (
                    c.execute(
                        sa.select(db.customer_orders).where(
                            db.customer_orders.c.order_id == prepared["order_id"]
                        )
                    )
                    .mappings()
                    .one()
                )
                customer_view = customer_case(c, owner["customer_id"], owner["store_id"], case_id)
                self.assertEqual(
                    customer_view["status"],
                    {
                        "refund": "refund_recorded",
                        "replace": "replacement_created",
                        "voucher": "voucher_issued",
                        "wait_and_recheck": "recheck_scheduled",
                    }[action],
                )
                self.assertEqual(customer_view["replacement_created"], action == "replace")

                self.assertEqual(
                    c.scalar(
                        sa.select(sa.func.count())
                        .select_from(db.customer_notifications)
                        .where(db.customer_notifications.c.case_id == case_id)
                    ),
                    2,
                )

    def test_conflict_investigation_persists_staff_workup(self):
        from datetime import UTC

        from decisionops.agents.investigation_worker import enqueue, work_once
        from decisionops.domain.cases import show_case
        from decisionops.store.delivery import queue
        from decisionops.store.delivery_seed import seed

        current = datetime.now(UTC)
        seed(self.engine, current)
        with self.engine.begin() as c:
            case_id = next(
                row["case_id"]
                for row in queue(c, "demo-store", current)
                if row["order_id"] == "CONFLICT"
            )
            case = show_case(c, case_id)
            enqueue(
                c,
                self.engine,
                case_id,
                "Check the conflicting records.",
                "REQ-conflict",
                case["generation"],
                "mock-specialists",
                actor="fictional-reviewer",
            )
        work_once(self.engine)
        with self.engine.connect() as c:
            case = show_case(c, case_id)
            summary = next(
                row["details"]
                for row in case["events"]
                if row["kind"] == "carrier_conflict_reviewed"
            )
        self.assertIsNone(case["proposal"])
        self.assertEqual(summary["status"], "needs_staff_review")
        self.assertEqual(
            {row["source"] for row in summary["source_summary"]}, {"carrier", "proof", "pickup"}
        )
        self.assertTrue(summary["draft_question"].endswith("?"))
        self.assertTrue(summary["suggestion"])

        from decisionops.store.carrier_findings import load_note, save_findings
        from decisionops.store.delivery import timeline

        with self.engine.begin() as c:
            records = timeline(c, "demo-store", "PARCEL-CONFLICT")
            source = next(row["id"] for row in records if row["original"].get("note"))
            with self.assertRaises(LookupError):
                load_note(c, "unrelated-case", source)
            note = load_note(c, case_id, source)
            findings = [{"kind": "model-read", "quote": note, "needs_staff_review": True}]
            with self.assertRaisesRegex(ValueError, "changed"):
                save_findings(
                    c, case_id, case["generation"] - 1, source, note, findings, "reviewer"
                )
            save_findings(c, case_id, case["generation"], source, note, findings, "reviewer")
            refreshed = show_case(c, case_id)
            self.assertIsNone(refreshed["proposal"])
            self.assertIn(
                findings,
                [
                    row["details"]["findings"]
                    for row in refreshed["events"]
                    if row["kind"] == "carrier_note_read"
                ],
            )

    def test_conflict_question_requires_staff_send_and_owned_customer_answer(self):
        import sqlalchemy as sa

        from decisionops.chat.conflict_questions import answer_question
        from decisionops.chat.customer import case as customer_case
        from decisionops.chat.customer_updates import send_staff_reply
        from decisionops.domain.cases import event, show_case
        from decisionops.store import schema as db
        from decisionops.store.delivery import queue
        from decisionops.store.portfolio_seed import seed

        now = datetime.now(timezone.utc)
        seed(self.engine, now)
        with self.engine.begin() as c:
            case_id = next(
                row["case_id"]
                for row in queue(c, "demo-store", now)
                if row["order_id"] == "SWEEP-CONFLICT"
            )
            owner = c.scalar(
                sa.select(db.customer_orders.c.customer_id).where(
                    db.customer_orders.c.order_id == "SWEEP-CONFLICT"
                )
            )
            question = "Could someone at the reception desk have accepted your parcel?"
            event(c, case_id, "carrier_conflict_reviewed", {"draft_question": question}, now)
            self.assertNotIn("conflict_question", customer_case(c, owner, "demo-store", case_id))
            reply = send_staff_reply(
                c,
                "demo-store",
                case_id,
                question,
                "conflict-review",
                "staff",
                conflict_question=True,
            )
            self.assertEqual(
                send_staff_reply(
                    c,
                    "demo-store",
                    case_id,
                    question,
                    "conflict-review",
                    "staff",
                    conflict_question=True,
                ),
                reply,
            )
            with self.assertRaisesRegex(ValueError, "already"):
                send_staff_reply(
                    c,
                    "demo-store",
                    case_id,
                    question,
                    "another-question",
                    "staff",
                    conflict_question=True,
                )
            self.assertEqual(
                customer_case(c, owner, "demo-store", case_id)["conflict_question"], question
            )
            with self.assertRaises(LookupError):
                answer_question(c, "another-customer", "demo-store", case_id, "No.")
            answer_question(c, owner, "demo-store", case_id, "Nobody accepted it.")
            self.assertNotIn("conflict_question", customer_case(c, owner, "demo-store", case_id))
            self.assertEqual(
                [
                    row["details"]["answer"]
                    for row in show_case(c, case_id)["events"]
                    if row["kind"] == "conflict_question_answered"
                ],
                ["Nobody accepted it."],
            )

    def test_staff_cannot_upload_evidence_and_images_stay_with_the_owned_case(self):
        from datetime import datetime, timezone
        from io import BytesIO

        from fastapi.testclient import TestClient
        from PIL import Image

        from decisionops.api.app import create_app
        from decisionops.domain import evidence_images
        from decisionops.domain.cases import open_case
        from decisionops.domain.read_tools import AssessmentRequest

        self.seeded()
        with self.engine.begin() as c:
            case = open_case(c, AssessmentRequest("LYON", "PARCEL-LYON", {"canvas-tote": 1}), NOW)
            other = open_case(
                c, AssessmentRequest("OVERDUE", "PARCEL-OVERDUE", {"canvas-tote": 1}), NOW
            )
            out = BytesIO()
            Image.new("RGB", (40, 30), "red").save(out, "JPEG")
            image = evidence_images.add_image(
                c,
                "demo-store",
                "draft",
                "customer_photo",
                "damage",
                out.getvalue(),
                customer_id="camille",
                case_id=case["id"],
                now=datetime(2026, 12, 1, tzinfo=timezone.utc),
            )
        staff = ("staff", "fictional-test-password")
        with TestClient(create_app(self.engine, username=staff[0], password=staff[1])) as client:
            base = "/api/cases/" + case["id"]
            body = {"kind": "damage", "format": "png", "encoded": "A" * 64, "generation": 0}
            # Staff upload is gone: nothing accepts a POST on this path any more.
            self.assertIn(
                client.post(base + "/visual-evidence", auth=staff, json=body).status_code,
                (404, 405),
            )
            self.assertEqual(client.get(base + "/evidence-images").status_code, 401)
            listed = client.get(base + "/evidence-images", auth=staff).json()["images"]
            self.assertEqual(
                [(i["id"], i["source"], i["kind"], i["read"]) for i in listed],
                [(image, "customer_photo", "damage", False)],
            )
            shown = client.get(base + "/evidence-images/" + image, auth=staff).json()
            self.assertEqual(shown["media_type"], "image/jpeg")
            self.assertEqual(
                client.get(
                    "/api/cases/" + other["id"] + "/evidence-images/" + image, auth=staff
                ).status_code,
                404,
            )
            self.assertEqual(
                client.get("/api/cases/" + other["id"] + "/evidence-images", auth=staff).json()[
                    "images"
                ],
                [],
            )
            # A typed reference is not evidence: only a damage photo on this case is accepted.
            verify = base + "/resolution-verification"
            generation = client.get(base, auth=staff).json()["generation"]
            for reference in ("fictional-damage-photo-1", "IMG-unknown"):
                refused = client.post(
                    verify,
                    auth=staff,
                    json={
                        "generation": generation,
                        "claim_type": "damaged",
                        "photo_reference": reference,
                    },
                )
                self.assertEqual(refused.status_code, 422, refused.text)
            other_generation = client.get("/api/cases/" + other["id"], auth=staff).json()[
                "generation"
            ]
            self.assertEqual(
                client.post(
                    "/api/cases/" + other["id"] + "/resolution-verification",
                    auth=staff,
                    json={
                        "generation": other_generation,
                        "claim_type": "damaged",
                        "photo_reference": image,
                    },
                ).status_code,
                422,
            )
            accepted = client.post(
                verify,
                auth=staff,
                json={"generation": generation, "claim_type": "damaged", "photo_reference": image},
            )
            self.assertEqual(accepted.status_code, 200, accepted.text)

    def test_portfolio_seed_has_three_cases_and_keeps_existing_fixture_profile(self):
        from decisionops.store.delivery import queue
        from decisionops.store.delivery_seed import seed as full_seed
        from decisionops.store.portfolio_seed import seed
        from decisionops.domain.read_tools import AssessmentRequest, read_assessment
        from decisionops.store import schema as db
        import sqlalchemy as sa

        seed(self.engine, NOW, compact=True)
        seed(self.engine, NOW, compact=True)
        full_seed(self.engine, NOW)
        with self.engine.connect() as c:
            cases = queue(c, "demo-store", NOW)
            expected = {"LYON", "OVERDUE", "CONFLICT"}
            self.assertEqual(len(cases), 3)
            self.assertEqual({row["order_id"] for row in cases}, expected)
            self.assertEqual(set(c.execute(sa.select(db.orders.c.id)).scalars()), expected)
            owners = set(
                c.execute(
                    sa.select(db.customer_orders.c.customer_id, db.customer_orders.c.order_id)
                )
            )
            self.assertEqual(
                owners,
                {
                    ("camille", "LYON"),
                    ("alex", "OVERDUE"),
                    ("chloe", "CONFLICT"),
                },
            )
            variants = dict(
                c.execute(
                    sa.select(db.order_lines.c.order_id, db.order_lines.c.variant_id).where(
                        db.order_lines.c.order_id.in_(expected)
                    )
                ).all()
            )
            self.assertEqual(
                variants,
                {"LYON": "canvas-tote", "OVERDUE": "linen-shirt", "CONFLICT": "leather-pouch"},
            )
            decisions = {
                row["order_id"]: read_assessment(
                    c,
                    AssessmentRequest(
                        row["order_id"], row["shipment_id"], {variants[row["order_id"]]: 1}
                    ),
                    NOW,
                )["decision"]["status"]
                for row in cases
            }
            self.assertEqual(decisions["LYON"], "eligible_to_propose")
            self.assertNotEqual(decisions["OVERDUE"], "eligible_to_propose")
            self.assertEqual(decisions["CONFLICT"], "needs_review")

    def test_portfolio_seed_preserves_existing_full_delivery_fixture(self):
        from decisionops.store.delivery import queue
        from decisionops.store.portfolio_seed import seed

        self.seeded()
        with self.engine.connect() as c:
            before = queue(c, "demo-store", NOW)
        seed(self.engine, NOW)
        with self.engine.connect() as c:
            self.assertEqual(queue(c, "demo-store", NOW), before)

    def test_demo_schema_upgrade_recovers_historical_order_number_and_seed_time(self):
        from alembic import command
        import sqlalchemy as sa

        from decisionops.store import schema as db
        from decisionops.store.delivery_seed import COMPACT_SEED_ID
        from decisionops.store.portfolio_seed import seed

        seed(self.engine, NOW, compact=True)
        with self.engine.begin() as c:
            self.config.attributes["connection"] = c
            command.downgrade(self.config, "0013")
            command.upgrade(self.config, "head")
            self.assertEqual(
                c.scalar(sa.select(db.orders.c.display_number).where(db.orders.c.id == "LYON")),
                "#FR-10482",
            )
            self.assertEqual(
                c.scalar(
                    sa.select(db.seed_versions.c.created_at).where(
                        db.seed_versions.c.id == COMPACT_SEED_ID
                    )
                ),
                NOW,
            )

    def test_seed_replay_known_totals_and_eligible_lyon(self):
        from decisionops.store.delivery import report, queue
        from decisionops.domain.read_tools import read_assessment, AssessmentRequest

        self.seeded()
        with self.engine.begin() as c:
            before = report(c, "demo-store", NOW)
            links = queue(c, "demo-store", NOW)
            self.assertEqual((before["completed"], before["open"], before["overdue"]), (3, 9, 8))
            lyon = next(row for row in links if row["order_id"] == "LYON")
            self.assertEqual(lyon["city"], "Lyon")
            result = read_assessment(
                c, AssessmentRequest("LYON", lyon["shipment_id"], {"canvas-tote": 1}), NOW
            )
            self.assertEqual(result["decision"]["status"], "eligible_to_propose")
        self.seeded()
        with self.engine.begin() as c:
            self.assertEqual(report(c, "demo-store", NOW), before)
            self.assertEqual(queue(c, "demo-store", NOW), links)
            self.assertEqual(report(c, "another-store", NOW)["completed"], 0)
            self.assertEqual(queue(c, "another-store", NOW), [])

    def test_nonreceipt_and_overdue_deduplicate_recover_without_status_reset(self):
        from decisionops.store.delivery import report_nonreceipt, scan, queue, ingest_event

        self.seeded()
        with self.engine.begin() as c:
            original = next(r for r in queue(c, "demo-store", NOW) if r["order_id"] == "LYON")
            report_nonreceipt(c, "demo-store", original["shipment_id"], NOW)
            scan(c, "demo-store", NOW)
            row = next(
                r for r in queue(c, "demo-store", NOW) if r["case_id"] == original["case_id"]
            )
            self.assertEqual(row["triggers"], ["nonreceipt", "overdue"])
            delivered = next(
                r for r in queue(c, "demo-store", NOW) if r["order_id"] == "NONRECEIPT"
            )
            self.assertEqual(delivered["carrier_status"], "delivered")
            self.assertEqual(delivered["triggers"], ["nonreceipt"])
            with self.assertRaises(ValueError):
                report_nonreceipt(c, "another-store", original["shipment_id"], NOW)
            transit = next(r for r in queue(c, "demo-store", NOW) if r["order_id"] == "OVERDUE")
            ingest_event(
                c,
                "demo-store",
                transit["shipment_id"],
                "fixture",
                "recovery",
                "delivered",
                NOW,
                {"verified": True},
                now=NOW,
            )
            scan(c, "demo-store", NOW)
            self.assertNotIn(
                transit["case_id"], [r["case_id"] for r in queue(c, "demo-store", NOW)]
            )
            kinds = (
                c.exec_driver_sql(
                    "SELECT kind FROM commerce_case_events WHERE case_id=%s", (transit["case_id"],)
                )
                .scalars()
                .all()
            )
            self.assertIn("delivery_recovered", kinds)

    def test_events_preserve_conflicting_identity_and_cannot_be_mutated(self):
        from decisionops.store.delivery import ingest_event, timeline
        import sqlalchemy as sa
        from sqlalchemy.exc import DBAPIError
        from decisionops.store import schema as db

        self.seeded()
        with self.engine.begin() as c:
            shipment = "PARCEL-LYON"
            before = timeline(c, "demo-store", shipment)
            same = ingest_event(
                c,
                "demo-store",
                shipment,
                "fixture",
                "lyon-loss",
                "lost",
                NOW - timedelta(hours=1),
                {"verified": True},
                now=NOW,
            )
            self.assertFalse(same["inserted"])
            self.assertEqual(timeline(c, "demo-store", shipment), before)
            ingest_event(
                c,
                "demo-store",
                shipment,
                "fixture",
                "late-transit",
                "in_transit",
                NOW - timedelta(days=3),
                {"verified": True},
                now=NOW,
            )
            self.assertEqual(
                c.execute(
                    sa.select(db.shipments.c.carrier_status).where(db.shipments.c.id == shipment)
                ).scalar_one(),
                "lost",
            )
            ingest_event(
                c,
                "demo-store",
                shipment,
                "fixture",
                "lyon-loss",
                "delivered",
                NOW - timedelta(hours=1),
                {"verified": True},
                now=NOW,
            )
            self.assertEqual(
                c.execute(
                    sa.select(db.shipments.c.carrier_status).where(db.shipments.c.id == shipment)
                ).scalar_one(),
                "unknown",
            )
            self.assertEqual(len(timeline(c, "demo-store", shipment)), len(before) + 2)
            with self.assertRaises(DBAPIError):
                with c.begin_nested():
                    c.execute(db.carrier_events.update().values(status="lost"))

    def test_report_clock_excludes_records_not_received_yet(self):
        from decisionops.store.delivery import report

        self.seeded()
        with self.engine.begin() as c:
            earlier = report(c, "demo-store", NOW - timedelta(hours=2))
            self.assertEqual(earlier["completed"], 0)
            self.assertEqual(earlier["open"], 12)
            self.assertIsNone(earlier["latest_carrier_receipt"])

    def test_local_week_completion_boundary_uses_verified_event_time(self):
        from decisionops.store.delivery import ingest_event, report, week_bounds

        self.seeded()
        with self.engine.begin() as c:
            start, _ = week_bounds(NOW)
            ingest_event(
                c,
                "demo-store",
                "PARCEL-FLIGHT",
                "fixture",
                "sunday-before",
                "delivered",
                start - timedelta(microseconds=1),
                {"verified": True},
                now=NOW,
            )
            self.assertEqual(report(c, "demo-store", NOW)["completed"], 3)
            ingest_event(
                c,
                "demo-store",
                "PARCEL-FLIGHT",
                "fixture",
                "monday-at",
                "delivered",
                start,
                {"verified": True},
                now=NOW,
            )
            self.assertEqual(report(c, "demo-store", NOW)["completed"], 4)

    def test_outage_replay_split_scope_and_staff_resolution(self):
        from decisionops.store.delivery import SimulatedCarrier, queue, scan
        from decisionops.domain.read_tools import AssessmentRequest, read_assessment
        from decisionops.domain.cases import escalate_case

        self.seeded()
        with self.engine.begin() as c:
            adapter = SimulatedCarrier()
            self.assertEqual(
                adapter.set_available(c, "demo-store", "PARCEL-LYON", False, NOW)["status"],
                "unknown",
            )
            self.assertIsNone(
                read_assessment(
                    c, AssessmentRequest("LYON", "PARCEL-LYON", {"canvas-tote": 1}), NOW
                )["facts"]["loss_confirmed"]
            )
            self.assertEqual(
                adapter.set_available(c, "demo-store", "PARCEL-LYON", True, NOW)["status"], "lost"
            )
            split = read_assessment(
                c, AssessmentRequest("SPLIT", "PARCEL-SPLIT-A", {"canvas-tote": 1}), NOW
            )
            self.assertEqual(split["decision"]["status"], "needs_review")
            self.assertIn("split_shipment", split["scope_reasons"])
            item = next(r for r in queue(c, "demo-store", NOW) if r["order_id"] == "LYON")
            escalate_case(c, item["case_id"], "Staff reviewing carrier dispute", NOW)
            scan(c, "demo-store", NOW)
            self.assertNotIn(item["case_id"], [r["case_id"] for r in queue(c, "demo-store", NOW)])
            self.assertEqual(
                c.exec_driver_sql(
                    "SELECT count(*) FROM commerce_case_events WHERE case_id=%s AND kind=%s",
                    (item["case_id"], "delivery_resolved"),
                ).scalar_one(),
                1,
            )

    def test_concurrent_scanners_create_one_case_and_trigger(self):
        from concurrent.futures import ThreadPoolExecutor
        from decisionops.store import schema as db
        from decisionops.store.delivery import scan

        self.seeded()
        with self.engine.begin() as c:
            c.execute(
                db.delivery_parcels.update()
                .where(db.delivery_parcels.c.shipment_id == "PARCEL-FLIGHT")
                .values(promised_at=NOW - timedelta(hours=1))
            )

        def run_scan(_):
            with (
                self.engine.connect().execution_options(isolation_level="READ COMMITTED") as c,
                c.begin(),
            ):
                return scan(c, "demo-store", NOW)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run_scan, range(2)))
        self.assertEqual(results[0], results[1])
        with self.engine.begin() as c:
            self.assertEqual(
                c.exec_driver_sql(
                    "SELECT count(*) FROM commerce_delivery_case_links WHERE shipment_id='PARCEL-FLIGHT'"
                ).scalar_one(),
                1,
            )
            self.assertEqual(
                c.exec_driver_sql(
                    "SELECT count(*) FROM commerce_case_events e JOIN commerce_delivery_case_links l ON e.case_id=l.case_id WHERE l.shipment_id='PARCEL-FLIGHT' AND e.kind='delivery_trigger_added'"
                ).scalar_one(),
                1,
            )

    def test_terminal_conflict_is_independent_of_receipt_order(self):
        import sqlalchemy as sa
        from decisionops.store import schema as db
        from decisionops.store.delivery import ingest_event, timeline

        self.seeded()
        with self.engine.begin() as c:
            for shipment, statuses in [
                ("PARCEL-FLIGHT", ("lost", "delivered")),
                ("PARCEL-OVERDUE", ("delivered", "lost")),
            ]:
                for status in statuses:
                    ingest_event(
                        c,
                        "demo-store",
                        shipment,
                        "fixture",
                        shipment + "-" + status,
                        status,
                        NOW - timedelta(minutes=30),
                        {"verified": True},
                        now=NOW,
                    )
                self.assertEqual(
                    c.execute(
                        sa.select(db.shipments.c.carrier_status).where(
                            db.shipments.c.id == shipment
                        )
                    ).scalar_one(),
                    "unknown",
                )
                self.assertEqual(len(timeline(c, "demo-store", shipment)), 3)

    def test_seed_first_hour_of_paris_week_still_has_three_completions(self):
        from decisionops.store.delivery_seed import seed
        from decisionops.store.delivery import report

        monday = datetime(2026, 11, 8, 23, 30, tzinfo=timezone.utc)
        seed(self.engine, monday)
        with self.engine.begin() as c:
            result = report(c, "demo-store", monday)
            self.assertEqual(result["completed"], 3)
            self.assertEqual(result["start"], "2026-11-09T00:00:00+01:00")

    def test_upgrade_0009_preserves_existing_fixture_and_readiness(self):
        from alembic import command
        from tests.support.seed_orders import seed as legacy_seed
        from decisionops.store.schema_readiness import validate_readiness

        # A second independent schema runs the actual supported 0009 upgrade.
        upgrade_schema = "delivery_upgrade_" + uuid.uuid4().hex
        from sqlalchemy.engine import make_url
        from decisionops.store.database import database_engine

        with self.admin.begin() as c:
            c.exec_driver_sql(f'CREATE SCHEMA "{upgrade_schema}"')
        engine = database_engine(
            make_url(os.environ["COMMERCE_TEST_DATABASE_URL"]).update_query_dict(
                {"options": "-csearch_path=" + upgrade_schema}
            )
        )
        try:
            with engine.begin() as c:
                self.config.attributes["connection"] = c
                command.upgrade(self.config, "0009")
            legacy_seed(engine, observed_at=NOW)
            with engine.begin() as c:
                snapshot = c.exec_driver_sql("SELECT * FROM shipments ORDER BY id").all()
                self.config.attributes["connection"] = c
                command.upgrade(self.config, "head")
                validate_readiness(c)
                self.assertEqual(
                    c.exec_driver_sql("SELECT * FROM shipments ORDER BY id").all(), snapshot
                )
            from decisionops.store.delivery_seed import seed

            seed(engine, NOW)
            with engine.begin() as c:
                self.assertEqual(
                    c.exec_driver_sql(
                        "SELECT * FROM shipments WHERE id LIKE %s ORDER BY id", ("SHIP-%",)
                    ).all(),
                    snapshot,
                )
        finally:
            engine.dispose()
            with self.admin.begin() as c:
                c.exec_driver_sql(f'DROP SCHEMA "{upgrade_schema}" CASCADE')

    def test_incomplete_parcel_manifest_cannot_stall_other_staff_work(self):
        from decisionops.store import schema as db
        from decisionops.store.delivery import scan
        from decisionops.agents.investigation_worker import work_once, enqueue
        from tests.support.seed_orders import seed
        from decisionops.domain.cases import open_case
        from decisionops.domain.read_tools import AssessmentRequest
        from decisionops.store.delivery_seed import seed as fr_seed
        from datetime import datetime, timezone

        current = datetime.now(timezone.utc)
        seed(self.engine, current)
        fr_seed(self.engine, current)
        with (
            self.engine.connect().execution_options(isolation_level="READ COMMITTED") as c,
            c.begin(),
        ):
            c.execute(
                db.delivery_triggers.delete().where(
                    db.delivery_triggers.c.shipment_id == "PARCEL-LYON"
                )
            )
            c.execute(
                db.delivery_case_links.delete().where(
                    db.delivery_case_links.c.shipment_id == "PARCEL-LYON"
                )
            )
            c.execute(
                db.shipment_lines.delete().where(db.shipment_lines.c.shipment_id == "PARCEL-LYON")
            )
            case = open_case(c, AssessmentRequest("ORD-1042", "SHIP-1042", {"shirt-blue-M": 1}))
            enqueue(
                c,
                self.engine,
                case["id"],
                "Missing parcel",
                "UNRELATED",
                case["generation"],
                "rules",
            )
            rows = scan(c, "demo-store", current)
            self.assertTrue(any(r["order_id"] == "LYON" for r in rows))
        self.assertEqual(work_once(self.engine)["state"], "proposed")

    def test_scanner_locks_existing_split_cases_before_new_order_fk(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        import sqlalchemy as sa
        from decisionops.store import schema as db
        from decisionops.store.delivery import scan
        from decisionops.domain.cases import lock_case, lock_business
        from decisionops.domain.read_tools import AssessmentRequest

        self.seeded()
        with self.engine.begin() as c:
            peer = c.execute(
                sa.select(db.delivery_case_links.c.case_id).where(
                    db.delivery_case_links.c.shipment_id == "PARCEL-SPLIT-B"
                )
            ).scalar_one()
            c.execute(
                db.delivery_triggers.delete().where(
                    db.delivery_triggers.c.shipment_id == "PARCEL-SPLIT-A"
                )
            )
            c.execute(
                db.delivery_case_links.delete().where(
                    db.delivery_case_links.c.shipment_id == "PARCEL-SPLIT-A"
                )
            )
        held, attempted = Event(), Event()

        def observe(c, cursor, statement, parameters, context, many):
            if (
                c.info.get("scan_probe")
                and "commerce_cases" in statement
                and "FOR UPDATE" in statement
            ):
                attempted.set()

        sa.event.listen(self.engine, "before_cursor_execute", observe)

        def reviewer():
            with (
                self.engine.connect().execution_options(isolation_level="READ COMMITTED") as c,
                c.begin(),
            ):
                lock_case(c, peer)
                held.set()
                self.assertTrue(attempted.wait(4), "Scanner did not reach case lock")
                lock_business(c, AssessmentRequest("SPLIT", "PARCEL-SPLIT-B", {"canvas-tote": 1}))

        def scanner():
            self.assertTrue(held.wait(4))
            with (
                self.engine.connect().execution_options(isolation_level="READ COMMITTED") as c,
                c.begin(),
            ):
                c.info["scan_probe"] = True
                try:
                    return scan(c, "demo-store", NOW)
                finally:
                    c.info.pop("scan_probe", None)

        try:
            with ThreadPoolExecutor(2) as pool:
                a = pool.submit(reviewer)
                b = pool.submit(scanner)
                a.result(10)
                self.assertTrue(b.result(10))
        finally:
            sa.event.remove(self.engine, "before_cursor_execute", observe)

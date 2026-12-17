"""Exercise the local recording setup with the normal case and sweep paths."""

from datetime import timedelta
import os
from pathlib import Path
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from decisionops.agents.graph import graph_schema
from decisionops.domain.cases import clock, verify_resolution_claim
from decisionops.domain.read_tools import AssessmentRequest, read_assessment
from decisionops.domain.resolution_evidence import resolution_eligibility
from decisionops.domain.resolution_policy import assess_options
from decisionops.store import schema as db
from decisionops.store.approval_settings import current
from decisionops.store.carrier_claims import claim_view, file_claim
from decisionops.store.carrier_findings import load_note
from decisionops.store.database import database_engine
from decisionops.store.delivery import queue, scan, timeline
from decisionops.store.portfolio_seed import seed
from decisionops.store.scheduled_sweep import run


@pytest.fixture
def migrated_engine():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    schema = "recording_seed_" + uuid.uuid4().hex
    admin = database_engine(url)
    engine = database_engine(
        make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    )
    with admin.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    try:
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            for name in (graph_schema(schema), schema):
                connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
        admin.dispose()


def test_recording_seed_preserves_clean_unreviewed_shots_on_restart(migrated_engine):
    engine = migrated_engine
    seed(engine, recording=True)
    with engine.begin() as connection:
        now = clock(connection)
        cases = {row["order_id"]: row for row in scan(connection, "demo-store", now)}
        lyon = cases["LOST-1"]["case_id"]
        assert (
            connection.scalar(
                sa.select(db.customer_orders.c.customer_id).where(
                    db.customer_orders.c.order_id == "LOST-1"
                )
            )
            == "camille"
        )
        assert (
            connection.scalar(
                sa.select(db.customer_reports.c.id).where(db.customer_reports.c.case_id == lyon)
            )
            is None
        )
        assert current(connection, "demo-store")["mode"] == "off"
        for order in ("LOST-3", "LOST-4", "REGULAR-9"):
            request = connection.scalar(
                sa.select(db.cases.c.request).where(db.cases.c.id == cases[order]["case_id"])
            )
            assessment = read_assessment(connection, AssessmentRequest(**request), now)
            assert all(value is True for value in assessment["facts"].values())
        conflict = cases["SWEEP-CONFLICT"]
        assert conflict["carrier_status"] == "unknown"
        records = timeline(connection, "demo-store", conflict["shipment_id"])
        signed = next(row for row in records if "Signed by" in row["original"].get("note", ""))
        assert "Signed by M. Renard" in load_note(connection, conflict["case_id"], signed["id"])
        hard = cases["REGULAR-1"]["case_id"]
        assert (
            connection.scalar(
                sa.select(db.verified_resolution_claims.c.case_id).where(
                    db.verified_resolution_claims.c.case_id == hard
                )
            )
            is None
        )
        verified = verify_resolution_claim(
            connection, hard, "damaged", "fixture-reviewer", photo_reference="fictional-photo"
        )
    seed(engine, recording=True)
    seed(engine)
    with engine.connect() as connection:
        assert {row["order_id"]: row["case_id"] for row in queue(connection, "demo-store")} == {
            order: row["case_id"] for order, row in cases.items()
        }
        assert (
            connection.scalar(
                sa.select(db.customer_reports.c.id).where(db.customer_reports.c.case_id == lyon)
            )
            is None
        )
        stored = connection.scalar(sa.select(db.cases.c.generation).where(db.cases.c.id == hard))
        assert stored == verified["generation"] == 1
        request = AssessmentRequest(**verified["request"])
        now = clock(connection)
        assessment = read_assessment(connection, request, now)
        eligibility = resolution_eligibility(connection, request, assessment, now, case_id=hard)
        assert assess_options(
            eligibility["claim_type"],
            eligibility["facts"],
            quantity=eligibility["quantity"],
            item_value_minor=eligibility["item_value_minor"],
            currency=eligibility["currency"],
        )["allowed"] == [{"action": "replace"}, {"action": "refund", "amount_minor": 2900}]


def test_armed_loss_is_detected_before_contact_and_has_a_filing_draft(migrated_engine):
    from decisionops.store import recording_seed

    engine = migrated_engine
    seed(engine, recording=True)
    with engine.begin() as connection:
        now = clock(connection)
        staged = timeline(connection, "demo-store", "PARCEL-REGULAR-10")
        assert any(row["verified"] and row["status"] == "lost" for row in staged)
        prime = run(connection, engine, "demo-store", "rules", now=now)
        assert prime["cases"] == 0
        assert "REGULAR-10" not in {row["order_id"] for row in queue(connection, "demo-store")}

    armed_at = now + timedelta(minutes=1)
    with engine.begin() as connection:
        assert recording_seed.arm_loss(connection, now=armed_at)["event"] == "armed"
        assert recording_seed.arm_loss(connection, now=armed_at)["event"] == "already_armed"
        # Exercise the race with a normal worker scan before the scheduled sweep.
        scan(connection, "demo-store", armed_at)
    with engine.begin() as connection:
        result = run(connection, engine, "demo-store", "rules", now=armed_at, force=True)
        assert result["cases"] == result["notified"] == 1
        case = connection.scalar(
            sa.select(db.cases.c.id).where(db.cases.c.order_id == "REGULAR-10")
        )
        notification = connection.execute(
            sa.select(
                db.customer_notifications.c.customer_id, db.customer_notifications.c.body
            ).where(
                db.customer_notifications.c.case_id == case,
                db.customer_notifications.c.title == "We noticed a parcel problem",
            )
        ).one()
        assert notification.customer_id == "alex"
        assert "#FR-10522" in notification.body
        claim = claim_view(connection, "demo-store", case, armed_at)
        assert claim["receipt"] is None
        assert claim["draft"]["carrier_confirmed"] is True
        filed = file_claim(
            connection,
            "demo-store",
            case,
            claim["draft"]["content_hash"],
            "fixture-reviewer",
            now=armed_at,
        )
        assert filed["receipt"]["recovered_minor"] == 2900


def test_recording_profile_requires_a_clean_database(migrated_engine):
    seed(migrated_engine)
    with pytest.raises(ValueError, match="fresh"):
        seed(migrated_engine, recording=True)


def test_local_demo_reset_prepares_another_recording_take(migrated_engine):
    from decisionops.store.demo_data import reset
    from decisionops.store.recording_seed import arm_loss

    engine = migrated_engine
    seed(engine, recording=True)
    with engine.begin() as connection:
        assert arm_loss(connection)["event"] == "armed"
        reset(connection, engine)
        assert not any(row["order_id"] == "REGULAR-10" for row in scan(connection, "demo-store"))
        assert arm_loss(connection)["event"] == "armed"


def test_fr_10508_is_a_customer_photo_against_the_carriers_proof_of_delivery(migrated_engine):
    from decisionops.agents import image_reading
    from decisionops.chat.copilot import conflict_card

    engine = migrated_engine
    seed(engine, recording=True)
    with engine.connect() as connection:
        cases = {row["order_id"]: row for row in scan(connection, "demo-store", clock(connection))}
        case_id = cases["SWEEP-CONFLICT"]["case_id"]
        stored = connection.execute(
            sa.select(db.evidence_images.c.source, db.evidence_images.c.kind).where(
                db.evidence_images.c.case_id == case_id
            )
        ).all()
        assert stored == [("customer_photo", "label")]  # the carrier's proof arrives via the port
        damage = connection.execute(
            sa.select(db.evidence_images.c.source, db.evidence_images.c.kind).where(
                db.evidence_images.c.case_id == cases["REGULAR-1"]["case_id"]
            )
        ).all()
        assert damage == [("customer_photo", "damage")]
        before = connection.execute(
            sa.select(db.cases.c.status, db.cases.c.generation).where(db.cases.c.id == case_id)
        ).one()

    image_reading._no_proof.clear()
    assert image_reading.import_carrier_proofs(engine, "demo-store", limit=50) == [case_id]

    class Vision:
        model = "fake-vision"

        def extract_image_json(self, instruction, features, image, schema):
            fields = [
                f["properties"]["field"]["const"]
                for f in schema["properties"]["findings"]["items"]["oneOf"]
            ]
            # The label photo shows the customer's own address; the carrier's proof shows a
            # door at another address.
            proof = "delivered_date" in fields
            # Only a transcription: the model is not told the order's address.
            assert features == {}
            value = {
                "address_text": "17 rue des Bleuets, Saint-Denis"
                if proof
                else "9 Rue des Lilas, 93200 Saint-Denis",
                "delivered_date": "2026-04-04",
            }
            return {
                "findings": [
                    {
                        "field": field,
                        "value": value.get(field, True),
                        "confidence": 0.9,
                        "region": {"left": 0.1, "top": 0.1, "right": 0.9, "bottom": 0.9},
                    }
                    for field in fields
                ]
            }

    image_reading._failed.clear()
    assert len(image_reading.read_pending(engine, "demo-store", Vision(), limit=50)) >= 3
    with engine.connect() as connection:
        card = conflict_card(connection, case_id)
        after = connection.execute(
            sa.select(db.cases.c.status, db.cases.c.generation).where(db.cases.c.id == case_id)
        ).one()
    assert after == before
    sources = {finding["source"] for finding in card["findings"]}
    assert {
        "Customer photo (parcel label)",
        "Carrier photo (proof of delivery)",
        "Carrier photo (signature)",
        "Carrier proof of delivery",
    } <= sources

    def code_check(source):
        return next(
            f
            for f in card["findings"]
            if f["source"] == source and f["field"] == "Address against the order"
        )

    customer_check = code_check("Customer photo (parcel label)")
    carrier_check = code_check("Carrier photo (proof of delivery)")
    assert customer_check["label"] == carrier_check["label"] == "code-verified"
    assert customer_check["value"] == "same as the order address"
    assert carrier_check["value"].startswith("different from the order address")
    assert carrier_check["needs_staff_review"] and not customer_check["needs_staff_review"]
    assert "An address in a photo differs from the order address" in card["verify"]
    transcribed = {
        f["source"]: f["value"]
        for f in card["findings"]
        if f["field"] == "Address read from the photo"
    }
    assert transcribed["Carrier photo (proof of delivery)"] == "17 rue des Bleuets, Saint-Denis"

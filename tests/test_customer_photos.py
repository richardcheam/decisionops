"""Customers attach photos to their own report; the worker reads them; nobody else can."""

import base64
from io import BytesIO

from PIL import Image

from test_commerce_intake import extraction
from test_commerce_sweep_seed import sweep as sweep  # noqa: F401  (fixture)


def jpeg(color):
    out = BytesIO()
    Image.new("RGB", (64, 48), color).save(out, "JPEG")
    return base64.b64encode(out.getvalue()).decode()


class FakeVision:
    model = "fake-vision"

    def __init__(self, findings=None, fail=False):
        self.calls = 0
        self.findings = findings
        self.fail = fail

    def extract_image_json(self, instruction, features, image, schema):
        self.calls += 1
        assert image[:3] == b"\xff\xd8\xff"
        if self.fail:
            raise TimeoutError("no model")
        return {
            "findings": self.findings
            if self.findings is not None
            else [
                {
                    "field": "damage_visible",
                    "value": True,
                    "confidence": 0.93,
                    "region": {"left": 0.1, "top": 0.1, "right": 0.8, "bottom": 0.8},
                }
            ]
        }


def test_photo_flow_ownership_linking_and_reading(sweep):  # noqa: F811
    from fastapi.testclient import TestClient
    import sqlalchemy as sa

    from decisionops.agents import image_reading
    from decisionops.api.app import create_app
    from decisionops.store import schema as db

    engine, _ = sweep
    camille = ("camille", "fictional-photo-camille")
    alex = ("alex", "fictional-photo-alex")
    app = create_app(
        engine,
        password="fictional-photo-manager",
        customer_accounts={
            camille[0]: {"password": camille[1], "customer_id": "camille"},
            alex[0]: {"password": alex[1], "customer_id": "alex"},
        },
        intake_extractor=lambda text: extraction(text),
    )
    with TestClient(app) as client:
        conversation = client.post("/customer-api/conversations", auth=camille, json={}).json()[
            "id"
        ]
        base = "/customer-api/conversations/" + conversation + "/intake"
        draft = client.post(
            base,
            auth=camille,
            json={"message": "Je n’ai jamais reçu mon colis.", "request_id": "p1"},
        ).json()
        draft = client.post(
            base + "/" + draft["id"] + "/answer",
            auth=camille,
            json={"message": "#FR-10501", "request_id": "p2"},
        ).json()
        assert draft["phase"] == "confirm"
        photos = base + "/" + draft["id"] + "/photos"

        stored = client.post(photos, auth=camille, json={"kind": "damage", "encoded": jpeg("red")})
        assert stored.status_code == 200, stored.text
        image_id = stored.json()["id"]
        assert (
            client.post(
                photos, auth=camille, json={"kind": "damage", "encoded": jpeg("red")}
            ).json()["id"]
            == image_id
        )
        listed = client.get(photos, auth=camille).json()["photos"]
        assert listed == [{"id": image_id, "kind": "damage"}]
        mine = client.get("/customer-api/photos/" + image_id, auth=camille)
        assert mine.status_code == 200 and mine.content[:3] == b"\xff\xd8\xff"
        assert "no-store" in mine.headers["cache-control"]
        assert client.get("/customer-api/photos/" + image_id, auth=alex).status_code == 404
        assert client.get(photos, auth=alex).status_code == 404
        assert (
            client.post(
                photos, auth=alex, json={"kind": "damage", "encoded": jpeg("red")}
            ).status_code
            == 404
        )
        assert client.get("/customer-api/photos/" + image_id).status_code == 401

        refused = client.post(
            photos,
            auth=camille,
            json={"kind": "damage", "encoded": base64.b64encode(b"%PDF-1.4 " * 10).decode()},
        )
        assert refused.status_code == 422 and "JPEG" in refused.json()["detail"]
        assert (
            client.post(
                photos, auth=camille, json={"kind": "damage", "encoded": "not base64!!"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                photos, auth=camille, json={"kind": "slip", "encoded": jpeg("red")}
            ).status_code
            == 422
        )
        for color in ("green", "blue"):
            assert (
                client.post(
                    photos, auth=camille, json={"kind": "damage", "encoded": jpeg(color)}
                ).status_code
                == 200
            )
        fourth = client.post(
            photos, auth=camille, json={"kind": "label", "encoded": jpeg("yellow")}
        )
        assert fourth.status_code == 422 and "at most 3" in fourth.json()["detail"]

        with engine.connect() as c:
            assert (
                c.scalar(
                    sa.select(db.evidence_images.c.case_id).where(
                        db.evidence_images.c.id == image_id
                    )
                )
                is None
            )
        filed = client.post(
            base + "/" + draft["id"] + "/submit", auth=camille, json={"request_id": "p3"}
        ).json()
        assert filed["phase"] == "filed"
        assert (
            client.post(
                photos, auth=camille, json={"kind": "damage", "encoded": jpeg("black")}
            ).status_code
            == 422
        )

    case_id = filed["case_id"]
    with engine.connect() as c:
        linked = (
            c.execute(
                sa.select(db.evidence_images.c.id).where(db.evidence_images.c.case_id == case_id)
            )
            .scalars()
            .all()
        )
        assert len(linked) == 3
        before = c.execute(
            sa.select(db.cases.c.status, db.cases.c.generation).where(db.cases.c.id == case_id)
        ).one()
        operations = c.scalar(sa.select(sa.func.count()).select_from(db.operations))

    from decisionops.chat.copilot import _findings

    with engine.connect() as c:
        shown = _findings(c, case_id)
    assert len(shown) == 3 and {f["label"] for f in shown} == {"unread"}
    assert {f["source"] for f in shown} == {"Customer photo (damage)"}
    assert all(f["needs_staff_review"] for f in shown)

    # No vision model, or a failing one: nothing is stored, the photos stay unread.
    assert image_reading.read_pending(engine, "demo-store", FakeVision(fail=True)) == []
    with engine.connect() as c:
        assert (
            c.scalar(
                sa.select(sa.func.count())
                .select_from(db.visual_evidence)
                .where(db.visual_evidence.c.case_id == case_id)
            )
            == 0
        )

    vision = FakeVision()
    image_reading._failed.clear()
    read = image_reading.read_pending(engine, "demo-store", vision, limit=5)
    assert set(linked) <= set(read)  # the seeded demo photos, if any, are read as well
    assert image_reading.read_pending(engine, "demo-store", vision, limit=5) == []
    calls = vision.calls
    assert calls >= len(read)  # a seeded demo photo this fake cannot answer may add a call
    with engine.connect() as c:
        rows = (
            c.execute(sa.select(db.visual_evidence).where(db.visual_evidence.c.case_id == case_id))
            .mappings()
            .all()
        )
        assert len(rows) == 3 and {r["source"] for r in rows} == {"customer_photo"}
        assert {r["actor"] for r in rows} == {"system:photo-reader"}
        finding = rows[0]["result"]["findings"][0]
        assert finding["kind"] == "model-read" and finding["confidence"] == 0.93
        after = c.execute(
            sa.select(db.cases.c.status, db.cases.c.generation).where(db.cases.c.id == case_id)
        ).one()
        assert after == before  # a reading never changes the case
        assert c.scalar(sa.select(sa.func.count()).select_from(db.operations)) == operations
    with engine.connect() as c:
        shown = _findings(c, case_id)
    assert {f["source"] for f in shown} == {"Customer photo (damage)"}
    assert {f["label"] for f in shown} == {"model-read"}
    assert {f["field"] for f in shown} == {"Damage visible"}


def test_reads_are_paced_and_a_throttled_model_is_asked_again_later(sweep):  # noqa: F811
    from decisionops.agents import image_reading

    engine, _ = sweep
    from datetime import datetime, timezone

    import sqlalchemy as sa

    from decisionops.domain import evidence_images
    from decisionops.store import schema as db

    # Our own unread photo, so the test does not depend on what other tests have read.
    with engine.begin() as c:
        case_id = c.scalar(sa.select(db.cases.c.id).order_by(db.cases.c.id).limit(1))
        out = BytesIO()
        Image.new("RGB", (64, 48), (30, 60, 90)).save(out, "JPEG")
        evidence_images.add_image(
            c,
            "demo-store",
            "paced:own",
            "customer_photo",
            "damage",
            out.getvalue(),
            customer_id="camille",
            case_id=case_id,
            now=datetime.now(timezone.utc),
        )
    image_reading._failed.clear()
    image_reading._last_call[0] = -1e9
    now = [10_000.0]
    ask = lambda model: image_reading.read_pending(  # noqa: E731
        engine, "demo-store", model, limit=1, min_interval=20, clock_fn=lambda: now[0]
    )
    throttled = FakeVision(fail=True)
    assert ask(throttled) == [] and throttled.calls == 1
    assert ask(throttled) == [] and throttled.calls == 1  # paced: no second call within 20 s
    now[0] += 25
    assert ask(throttled) == [] and throttled.calls == 1  # the failed photo waits 60 s
    (image_id,) = image_reading._failed
    assert image_reading._failed[image_id][1] == 60
    now[0] += 40
    assert ask(throttled) == [] and throttled.calls == 2
    assert image_reading._failed[image_id][1] == 120  # backs off, up to five minutes
    now[0] += 1_000
    assert ask(FakeVision(findings=[])) in ([], [image_id])
    image_reading._failed.clear()

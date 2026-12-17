"""Read customer and carrier images once the case exists.

A reading is a read, not an action: it stores model-read findings (with a confidence and the
image's source) and a case event. It never approves, creates, escalates or messages anyone, and
it never changes the case state. Without a vision model nothing is stored and the photo stays
"unread" for a person to look at.
"""

import json
import time

import sqlalchemy as sa

from decisionops.domain.cases import clock, event, identifier, lock_case
from decisionops.domain.visual_evidence import read_visual_bytes
from decisionops.store import schema as db

ACTOR = "system:photo-reader"
THRESHOLD = 0.8
RETRY_AFTER_SECONDS = 300
RETRY_FIRST_SECONDS = 60  # a throttled vision model usually recovers within a minute
ERROR_TEXT_CHARS = 200


def error_text(error):
    """The exception's message for the log: one line, cut short. Never the image or the model's reply."""
    return " ".join(str(error).split())[:ERROR_TEXT_CHARS]


def reader_details(vision):
    """Which vision model read the photo and which ones could not, for the trace. Empty for a single model."""
    failed = list(getattr(vision, "failed", ()) or ())
    answered = getattr(vision, "answered", None)
    if not failed and not answered:
        return {}
    return {"read_by": answered or "none", "failed_before": failed}


def provider_failure(*models):
    """Why the last call of these models failed, as the provider reported it: {"failure": "throttling", "code": ...}."""
    for model in models:
        found = getattr(model, "last_failure", None)
        if found:
            return {"provider_failure": found[0], "provider_code": found[1]}
    return {}


def note_retrying(engine, row):
    """Remember, once per image, that its read is waiting to be retried, so the evidence card can say so.

    The retry schedule lives in this worker's memory and the card is built by the API, so the state is stored
    as a case event. One event per image, however many retries follow. Display only: it changes nothing.
    """
    try:
        with engine.begin() as connection:
            if connection.scalar(
                sa.select(sa.literal(1)).where(
                    sa.exists().where(
                        db.case_events.c.case_id == row["case_id"],
                        db.case_events.c.kind == "photo_read_retrying",
                        db.case_events.c.details["image_id"].astext == row["id"],
                    )
                )
            ):
                return
            event(
                connection,
                row["case_id"],
                "photo_read_retrying",
                {"image_id": row["id"], "kind": row["kind"], "source": row["source"]},
                clock(connection),
            )
    except sa.exc.SQLAlchemyError as error:
        print(
            json.dumps({"event": "photo_retry_note_failed", "error_kind": type(error).__name__}),
            flush=True,
        )


_failed = {}  # image id -> (when it failed, how long to wait before asking again)
_last_call = [-1e9]


def pending(connection, store_id, limit=3):
    images, read = db.evidence_images, db.visual_evidence
    return (
        connection.execute(
            sa.select(
                images.c.id,
                images.c.case_id,
                images.c.source,
                images.c.kind,
                images.c.content,
                images.c.width,
                images.c.height,
            )
            .outerjoin(read, read.c.image_id == images.c.id)
            .where(
                images.c.store_id == store_id,
                images.c.case_id.is_not(None),
                read.c.id.is_(None),
            )
            .order_by(images.c.created_at)
            .limit(limit + len(_failed))
        )
        .mappings()
        .all()
    )


def link_to_case(connection, store_id, report_ref, case_id):
    """Attach the photos of one intake to the case it opened. Only unattached images move."""
    images = db.evidence_images
    return connection.execute(
        images.update()
        .where(
            images.c.store_id == store_id,
            images.c.report_ref == report_ref,
            images.c.case_id.is_(None),
        )
        .values(case_id=case_id)
    ).rowcount


def read_pending(
    engine, store_id, vision, *, text_model=None, limit=3, min_interval=0, clock_fn=time.monotonic
):
    """Read up to `limit` unread images. Returns the ids that were stored.

    `min_interval` spaces the model calls apart: vision models have small request quotas, and an
    unread photo is only shown to a person as "not read yet", so waiting costs nothing.
    """
    from decisionops.agents.observability import traced_turn

    if min_interval and clock_fn() - _last_call[0] < min_interval:
        return []

    def due(image_id):
        entry = _failed.get(image_id)
        return entry is None or clock_fn() - entry[0] >= entry[1]

    with engine.connect() as connection:
        todo = [row for row in pending(connection, store_id, limit) if due(row["id"])][:limit]
    stored = []
    for row in todo:
        _last_call[0] = clock_fn()
        details = {}
        try:
            with traced_turn("Photo reading", case_id=row["case_id"], details=details):
                try:
                    result = read_visual_bytes(
                        bytes(row["content"]),
                        row["width"],
                        row["height"],
                        row["kind"],
                        source_id=row["id"],
                        threshold=THRESHOLD,
                        vision=vision,
                        text_model=text_model,
                    )
                finally:
                    details.update(reader_details(vision))
        except (ValueError, TimeoutError, OSError) as error:
            earlier = _failed.get(row["id"])
            delay = min(RETRY_AFTER_SECONDS, earlier[1] * 2) if earlier else RETRY_FIRST_SECONDS
            _failed[row["id"]] = (clock_fn(), delay)
            print(
                json.dumps(
                    {
                        "event": "photo_read_failed",
                        "kind": row["kind"],
                        "error_kind": type(error).__name__,
                        "error": error_text(error),
                        **provider_failure(vision, text_model),
                        "retry_in_seconds": delay,
                    }
                ),
                flush=True,
            )
            note_retrying(engine, row)
            continue
        with engine.begin() as connection:
            if connection.scalar(
                sa.select(db.visual_evidence.c.id).where(db.visual_evidence.c.image_id == row["id"])
            ):
                continue
            case = lock_case(connection, row["case_id"])
            now = clock(connection)
            source_id = identifier("VISUAL")
            connection.execute(
                db.visual_evidence.insert().values(
                    id=source_id,
                    case_id=row["case_id"],
                    generation=case["generation"],
                    actor=ACTOR,
                    kind=row["kind"],
                    preview=bytes(row["content"]),
                    result=result,
                    created_at=now,
                    source=row["source"],
                    image_id=row["id"],
                )
            )
            event(
                connection,
                row["case_id"],
                "visual_evidence_read",
                {
                    "source_id": source_id,
                    "image_id": row["id"],
                    "kind": row["kind"],
                    "source": row["source"],
                    "findings": result["findings"],
                },
                now,
            )
        _failed.pop(row["id"], None)
        stored.append(row["id"])
    return stored


_no_proof = {}


def import_carrier_proofs(
    engine, store_id, *, carrier_factory=None, limit=5, clock_fn=time.monotonic
):
    """Ask the carrier port for each open case's proof of delivery and keep a clean copy.

    This is a read through the port (in-process or the `demo-carrier` MCP server). The photo and
    the signature go through the same image checks as customer photos, with source `carrier`.
    The location is the carrier's own record and is stored as a fact, not as a model reading.
    """
    from decisionops.domain import evidence_images as images
    from decisionops.platforms import client

    factory = carrier_factory or client.carrier
    cases, events, parcels = db.cases, db.case_events, db.delivery_parcels
    with engine.connect() as connection:
        shipment = cases.c.request["shipment_id"].as_string()
        todo = connection.execute(
            sa.select(cases.c.id, shipment.label("shipment_id"))
            .join(parcels, parcels.c.shipment_id == shipment)
            .where(
                parcels.c.store_id == store_id,
                cases.c.status.not_in(("executed", "rejected")),
                ~sa.exists().where(
                    events.c.case_id == cases.c.id, events.c.kind == "carrier_proof_received"
                ),
            )
            .order_by(cases.c.created_at)
        ).all()
    imported = []
    for case_id, shipment_id in todo:
        if len(imported) >= limit:
            break
        if clock_fn() - _no_proof.get(case_id, -RETRY_AFTER_SECONDS) < RETRY_AFTER_SECONDS:
            continue
        with engine.begin() as connection:
            try:
                proof = factory(connection, store_id).proof_of_delivery(shipment_id)
            except Exception:  # noqa: BLE001  the carrier may be down; ask again later
                _no_proof[case_id] = clock_fn()
                continue
            if not proof:
                _no_proof[case_id] = clock_fn()
                continue
            import base64

            now = clock(connection)
            lock_case(connection, case_id)
            stored, refused = 0, 0
            for field, kind in (("photo", "proof_of_delivery"), ("signature", "signature")):
                if not proof.get(field):
                    continue
                try:
                    images.add_image(
                        connection,
                        store_id,
                        shipment_id,
                        "carrier",
                        kind,
                        base64.b64decode(proof[field], validate=True),
                        case_id=case_id,
                        now=now,
                    )
                    stored += 1
                except (images.ImageRejected, ValueError):
                    refused += 1
            event(
                connection,
                case_id,
                "carrier_proof_received",
                {
                    "shipment_id": shipment_id,
                    "delivered_at": proof.get("delivered_at"),
                    "location": proof.get("location"),
                    "images": stored,
                    "refused": refused,
                },
                now,
            )
        _no_proof.pop(case_id, None)
        imported.append(case_id)
    return imported

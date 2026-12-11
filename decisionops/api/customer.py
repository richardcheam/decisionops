"""Customer-only API; authentication and ownership are server checks."""

import hmac
import os
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import Field
from decisionops.chat import customer
from decisionops.store import customer_notifications
from decisionops.store.customer_seed import SWEEP_NAMES


def install(
    app,
    *,
    transaction,
    mutation,
    StrictBody,
    ConversationMessage,
    store_id,
    staff_names,
    valid_password,
    accounts=None,
    router=None,
    narrator=None,
    intake_extractor=None,
    public=False,
):
    configured = dict(accounts or {}) if not public else {}
    for name in () if public else SWEEP_NAMES:
        password = os.environ.get("COMMERCE_CUSTOMER_" + name.upper() + "_PASSWORD")
        if password:
            configured.setdefault(name, {"password": password, "customer_id": name})
    for name, account in configured.items():
        if (
            name in staff_names
            or not 1 <= len(name) <= 128
            or not valid_password(account.get("password", ""))
            or account.get("customer_id") not in SWEEP_NAMES
        ):
            raise ValueError("Invalid local customer account")
    basic = HTTPBasic(auto_error=False)

    def private_principal(credentials: HTTPBasicCredentials | None = Depends(basic)):
        account = configured.get(credentials.username) if credentials else None
        # Uniform response; never fall through to staff authentication.
        expected = account["password"] if account else "unconfigured-fictional-customer"
        supplied = credentials.password if credentials else ""
        matched = hmac.compare_digest(supplied.encode(), expected.encode())
        if not account or not matched:
            raise HTTPException(401, "Customer authentication required")
        return account["customer_id"]

    from decisionops.api.sandbox import customer_principal

    principal = customer_principal if public else private_principal
    api = APIRouter(prefix="/customer-api", dependencies=[Depends(principal)])

    class Selection(StrictBody):
        order_id: Annotated[str, Field(min_length=1, max_length=128)]
        shipment_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None

    class ReadUpdates(StrictBody):
        ids: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
            default_factory=list, max_length=20
        )
        all: bool = False

    def run(fn, readonly=False):
        try:
            with transaction(readonly) as c:
                return fn(c)
        except LookupError:
            raise HTTPException(404, "Requested customer record not found") from None

    @api.get("/session")
    def session(identity: str = Depends(principal)):
        return {
            "customer_id": identity,
            "display_name": SWEEP_NAMES[identity],
            "store_id": store_id,
            "role": "customer",
            "structured_intake": intake_extractor is not None,
        }

    @api.get("/notifications")
    def notifications(identity: str = Depends(principal)):
        return run(lambda c: customer_notifications.feed(c, identity, store_id), True)

    @api.post("/notifications/read", dependencies=[Depends(mutation)])
    def read_notifications(body: ReadUpdates, identity: str = Depends(principal)):
        if bool(body.ids) == body.all:
            raise HTTPException(422, "Choose notification IDs or all notifications")
        return run(
            lambda c: customer_notifications.mark_read(c, identity, store_id, body.ids, body.all)
        )

    @api.get("/orders")
    def orders(identity: str = Depends(principal)):
        return run(lambda c: customer.orders(c, identity, store_id), True)

    @api.get("/orders/{order_id}")
    def order(order_id: str, identity: str = Depends(principal)):
        return run(lambda c: customer.order(c, identity, store_id, order_id), True)

    @api.get("/parcels/{shipment_id}")
    def parcel(shipment_id: str, identity: str = Depends(principal)):
        return run(lambda c: customer.parcel(c, identity, store_id, shipment_id), True)

    @api.get("/cases/{case_id}")
    def case(case_id: str, identity: str = Depends(principal)):
        return run(lambda c: customer.case(c, identity, store_id, case_id), True)

    class CasePhoto(StrictBody):
        kind: Literal["damage", "wrong_item", "label"]
        encoded: Annotated[str, Field(min_length=32, max_length=7_000_000)]

    @api.post("/cases/{case_id}/photos", dependencies=[Depends(mutation)])
    def add_case_photo(case_id: str, body: CasePhoto, identity: str = Depends(principal)):
        import base64
        import binascii

        from decisionops.domain.evidence_images import ImageRejected
        from decisionops.store import photo_requests

        if public:
            raise HTTPException(403, "Photo upload is turned off in the public demo")
        try:
            data = base64.b64decode(body.encoded, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(422, "The photo could not be read") from None
        try:
            image = run(
                lambda c: photo_requests.customer_add_photo(
                    c, store_id, case_id, identity, body.kind, data
                )
            )
        except ImageRejected as error:
            raise HTTPException(422, str(error)) from None
        return {"id": image, "kind": body.kind}

    class ConflictAnswer(StrictBody):
        answer: Annotated[str, Field(min_length=1, max_length=1000)]

    @api.post("/cases/{case_id}/conflict-answer", dependencies=[Depends(mutation)])
    def answer_conflict(case_id: str, body: ConflictAnswer, identity: str = Depends(principal)):
        from decisionops.chat.conflict_questions import answer_question

        return run(lambda c: answer_question(c, identity, store_id, case_id, body.answer))

    @api.post("/conversations", status_code=201, dependencies=[Depends(mutation)])
    def create(body: StrictBody, identity: str = Depends(principal)):
        return run(lambda c: customer.create(c, identity, store_id))

    @api.get("/conversations/{conversation_id}")
    def conversation(conversation_id: str, identity: str = Depends(principal)):
        return run(lambda c: customer.view(c, conversation_id, identity, store_id), True)

    @api.post("/conversations/{conversation_id}/select", dependencies=[Depends(mutation)])
    def select(conversation_id: str, body: Selection, identity: str = Depends(principal)):
        return run(
            lambda c: customer.select(
                c, conversation_id, identity, store_id, body.order_id, body.shipment_id
            )
        )

    @api.post("/conversations/{conversation_id}/messages", dependencies=[Depends(mutation)])
    def message(
        conversation_id: str,
        body: ConversationMessage,
        request: Request,
        identity: str = Depends(principal),
    ):
        from decisionops.chat.stream import CONTENT_TYPE, stream_reply

        def reply():
            return run(
                lambda c: customer.message(
                    c, conversation_id, identity, store_id, body.message, body.request_id, router
                )
            )

        if CONTENT_TYPE in request.headers.get("accept", ""):
            run(lambda c: customer.owned_conversation(c, conversation_id, identity, store_id), True)
            return stream_reply(reply, narrator=narrator, progress="Checking how I can help")
        return reply()

    if intake_extractor is not None:
        from decisionops.chat import intake_workflow

        class IntakeSubmit(StrictBody):
            request_id: Annotated[str, Field(min_length=1, max_length=128)]

        @api.post("/conversations/{conversation_id}/intake", dependencies=[Depends(mutation)])
        def start_intake(
            conversation_id: str, body: ConversationMessage, identity: str = Depends(principal)
        ):
            run(lambda c: customer.owned_conversation(c, conversation_id, identity, store_id), True)
            saved = run(
                lambda c: intake_workflow.find(
                    c, conversation_id, identity, store_id, request_id=body.request_id
                ),
                True,
            )
            try:
                raw = None if saved else intake_workflow.extract(intake_extractor, body.message)
                return run(
                    lambda c: intake_workflow.prepare(
                        c, conversation_id, identity, store_id, body.message, body.request_id, raw
                    )
                )
            except (ValueError, TimeoutError):
                raise HTTPException(422, "Could not read this report. Please try again.") from None

        @api.get("/conversations/{conversation_id}/intake/requests/{request_id}")
        def read_intake_request(
            conversation_id: str, request_id: str, identity: str = Depends(principal)
        ):
            def read(connection):
                row = intake_workflow.find(
                    connection, conversation_id, identity, store_id, request_id=request_id
                )
                if row is None:
                    raise LookupError("Intake not found")
                return intake_workflow.public(row)

            return run(read, True)

        @api.get("/conversations/{conversation_id}/intake/{draft}")
        def read_intake(conversation_id: str, draft: str, identity: str = Depends(principal)):
            def read(connection):
                row = intake_workflow.find(
                    connection, conversation_id, identity, store_id, id=draft
                )
                if row is None:
                    raise LookupError("Intake not found")
                return intake_workflow.public(row)

            return run(read, True)

        @api.post(
            "/conversations/{conversation_id}/intake/{draft}/answer",
            dependencies=[Depends(mutation)],
        )
        def answer_intake(
            conversation_id: str,
            draft: str,
            body: ConversationMessage,
            identity: str = Depends(principal),
        ):
            saved = run(
                lambda c: intake_workflow.find(c, conversation_id, identity, store_id, id=draft),
                True,
            )
            refinement = None
            if saved and saved["state"]["phase"] == "clarify":
                text = saved["message"] + "\n" + body.message
                if len(text.encode("utf-8")) <= 4000:
                    try:
                        refinement = intake_workflow.parse_claim(
                            intake_workflow.extract(intake_extractor, text), text
                        )
                    except (ValueError, TimeoutError):
                        pass
            try:
                return run(
                    lambda c: intake_workflow.advance(
                        c,
                        conversation_id,
                        identity,
                        store_id,
                        draft,
                        body.request_id,
                        answer=body.message,
                        refinement=refinement,
                    )
                )
            except ValueError as error:
                raise HTTPException(409, str(error)) from None

        @api.post(
            "/conversations/{conversation_id}/intake/{draft}/submit",
            dependencies=[Depends(mutation)],
        )
        def submit_intake(
            conversation_id: str, draft: str, body: IntakeSubmit, identity: str = Depends(principal)
        ):
            try:
                return run(
                    lambda c: intake_workflow.advance(
                        c, conversation_id, identity, store_id, draft, body.request_id
                    )
                )
            except ValueError as error:
                raise HTTPException(409, str(error)) from None

        class PhotoUpload(StrictBody):
            kind: Literal["damage", "wrong_item", "label"]
            encoded: Annotated[str, Field(min_length=32, max_length=7_000_000)]

        @api.post(
            "/conversations/{conversation_id}/intake/{draft}/photos",
            dependencies=[Depends(mutation)],
        )
        def attach_photo(
            conversation_id: str,
            draft: str,
            body: PhotoUpload,
            identity: str = Depends(principal),
        ):
            import base64
            import binascii

            from decisionops.domain import evidence_images
            from decisionops.domain.cases import clock

            if public:
                raise HTTPException(403, "Photo upload is turned off in the public demo")
            try:
                data = base64.b64decode(body.encoded, validate=True)
            except (binascii.Error, ValueError):
                raise HTTPException(422, "The photo could not be read") from None

            def save(connection):
                row = intake_workflow.find(
                    connection, conversation_id, identity, store_id, id=draft
                )
                if row is None:
                    raise LookupError("Intake not found")
                if row["state"].get("phase") == "filed":
                    raise evidence_images.ImageRejected("This report was already sent.")
                image = evidence_images.add_image(
                    connection,
                    store_id,
                    draft,
                    "customer_photo",
                    body.kind,
                    data,
                    customer_id=identity,
                    now=clock(connection),
                )
                return {"id": image, "kind": body.kind}

            try:
                return run(save)
            except evidence_images.ImageRejected as error:
                raise HTTPException(422, str(error)) from None

        @api.get("/conversations/{conversation_id}/intake/{draft}/photos")
        def list_photos(conversation_id: str, draft: str, identity: str = Depends(principal)):
            import sqlalchemy as sa

            from decisionops.store import schema as db

            def read(connection):
                if (
                    intake_workflow.find(connection, conversation_id, identity, store_id, id=draft)
                    is None
                ):
                    raise LookupError("Intake not found")
                table = db.evidence_images
                rows = connection.execute(
                    sa.select(table.c.id, table.c.kind)
                    .where(
                        table.c.store_id == store_id,
                        table.c.report_ref == draft,
                        table.c.customer_id == identity,
                        table.c.source == "customer_photo",
                    )
                    .order_by(table.c.created_at)
                ).mappings()
                return {"photos": [dict(row) for row in rows]}

            return run(read, True)

        @api.get("/photos/{image_id}")
        def read_photo(image_id: str, identity: str = Depends(principal)):
            from decisionops.domain import evidence_images

            image = run(
                lambda c: evidence_images.read_image(c, store_id, image_id, customer_id=identity),
                True,
            )
            if image is None:
                raise HTTPException(404, "Requested customer record not found")
            return Response(
                bytes(image["content"]),
                media_type="image/jpeg",
                headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
            )

    app.include_router(api)

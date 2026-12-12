"""Integration API v1 (M17-B): signed intake from a helpdesk or carrier.

Every request carries `X-DecisionOps-Key`, `X-DecisionOps-Timestamp` (unix seconds, within five
minutes) and `X-DecisionOps-Signature: v1=<hex HMAC-SHA256 of "<timestamp>." + raw body>`. An event
id makes a request idempotent: the same event returns the stored result, and the same id with
different content is refused. Text and photos from outside are untrusted, like any customer input.
"""

import socket
from datetime import datetime
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, model_validator

from decisionops.net import safe_http
from decisionops.store import integrations, intake

EventId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PhotoIn(Strict):
    url: Annotated[str, Field(max_length=500, description="https URL of the photo")]
    kind: Literal["damage", "wrong_item", "label"]


class MessageIn(Strict):
    event_id: EventId
    order: Annotated[
        str | None, Field(max_length=40, description="Order number, e.g. FR-10501")
    ] = None
    contact_email: Annotated[str | None, Field(max_length=254)] = None
    shipment_id: Annotated[str | None, Field(max_length=128)] = None
    text: Annotated[str, Field(min_length=1, max_length=2000)]
    photos: Annotated[list[PhotoIn], Field(max_length=3)] = []

    @model_validator(mode="after")
    def reference(self):
        if not (self.order or self.contact_email):
            raise ValueError("Give an order number or a contact email")
        return self


class ProofIn(Strict):
    photo_url: Annotated[str | None, Field(max_length=500)] = None
    location_label: Annotated[str | None, Field(max_length=160)] = None
    latitude: Annotated[float | None, Field(ge=-90, le=90)] = None
    longitude: Annotated[float | None, Field(ge=-180, le=180)] = None


class CarrierEventIn(Strict):
    event_id: EventId
    shipment_id: Annotated[str, Field(min_length=1, max_length=128)]
    status: Literal["lost", "in_transit", "delivered", "unknown"]
    event_at: datetime
    carrier: Annotated[str | None, Field(max_length=80)] = None
    proof: ProofIn | None = None

    @model_validator(mode="after")
    def aware(self):
        if self.event_at.tzinfo is None:
            raise ValueError("event_at needs a timezone")
        return self


def create_v1(engine, *, store_id, mode="rules", model_name=None, resolver=None, transport=None):
    resolver = resolver or socket.getaddrinfo
    app = FastAPI(
        title="DecisionOps integration API",
        version="1",
        description=__doc__,
        docs_url="/docs",
        openapi_url="/openapi.json",
        redoc_url=None,
    )

    def tx():
        connection = engine.connect().execution_options(isolation_level="READ COMMITTED")
        return connection, connection.begin()

    def authenticate(request_headers, raw):
        connection, transaction = tx()
        with connection:
            with transaction:
                try:
                    key = integrations.verify(
                        connection,
                        request_headers.get("x-decisionops-key"),
                        request_headers.get("x-decisionops-timestamp"),
                        request_headers.get("x-decisionops-signature"),
                        raw,
                    )
                except integrations.SignatureRefused as problem:
                    if problem.reason == "not_configured":
                        raise HTTPException(503, "Integration signing is not configured") from None
                    raise HTTPException(401, "Request signature is not valid") from None
        if key["store_id"] != store_id:
            raise HTTPException(401, "Request signature is not valid")
        return dict(key)

    async def signed(request: Request):
        raw = await request.body()
        key = await run_in_threadpool(authenticate, request.headers, raw)
        return key, raw

    def fetch(url):
        try:
            return safe_http.fetch_image(url, resolver=resolver, transport=transport), None
        except safe_http.UnsafeUrl as problem:
            return None, str(problem)

    def run(work):
        connection, transaction = tx()
        with connection:
            with transaction:
                connection.exec_driver_sql("SET LOCAL statement_timeout='15s'")
                try:
                    return work(connection)
                except intake.IntakeRefused as problem:
                    raise HTTPException(
                        problem.status, {"code": problem.code, "message": str(problem)}
                    ) from None
                except ValueError as problem:
                    raise HTTPException(
                        409, {"code": "conflict", "message": str(problem)}
                    ) from None

    @app.post(
        "/intake/messages", summary="A customer message from a helpdesk, email gateway or chat"
    )
    def messages(body: MessageIn, auth=Depends(signed)):
        """Opens or updates a case like the customer site: only a clear report of a missing
        parcel does. Photos are fetched from https URLs on public addresses only."""
        key, raw = auth
        digest = intake.body_hash(raw)
        photos = [(p.kind, *fetch(p.url)) for p in body.photos]
        return run(
            lambda c: intake.receive_message(
                c,
                engine,
                store_id,
                key,
                body.model_dump(exclude={"photos"}),
                digest,
                photos,
                mode=mode,
                model_name=model_name,
            )
        )

    @app.post(
        "/intake/carrier-events",
        summary="A carrier tracking event, optionally with proof of delivery",
    )
    def carrier_events(body: CarrierEventIn, auth=Depends(signed)):
        """Feeds the sweep through the idempotent carrier ingest. Proof photos are re-encoded
        and stored with source `carrier`."""
        key, raw = auth
        digest = intake.body_hash(raw)
        proof = (None, None)
        if body.proof and body.proof.photo_url:
            proof = fetch(body.proof.photo_url)
        data = body.model_dump()
        return run(lambda c: intake.receive_carrier_event(c, store_id, key, data, digest, proof))

    return app

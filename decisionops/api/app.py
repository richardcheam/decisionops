"""Authenticated single-store API; background work is queued, never run on polling."""

from contextlib import asynccontextmanager, contextmanager
import logging
import hmac
import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, Field, field_validator
from psycopg import Error as PsycopgError
import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from decisionops.domain.overrides import OverrideCode
from decisionops.store.database import database_engine
from decisionops.store import schema as db
from decisionops.domain.cases import (
    open_case,
    show_case,
    review_case,
    escalate_case,
    lock_case,
    identifier,
)
from decisionops.chat.actions import ModelActionAdapter, ModelUnavailable
from decisionops.chat.fallback import FallbackModel
from decisionops.domain.jobs import enqueue, get_job
from decisionops.domain.execution import reconcile
from decisionops.domain.read_tools import AssessmentRequest


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CaseRequest(StrictBody):
    order_id: Annotated[str, Field(min_length=1, max_length=128)]
    shipment_id: Annotated[str, Field(min_length=1, max_length=128)]
    items: Annotated[
        dict[
            Annotated[str, Field(min_length=1, max_length=128)],
            Annotated[int, Field(ge=1, le=1000)],
        ],
        Field(min_length=1, max_length=100),
    ]


class ResolutionSelection(StrictBody):
    generation: Annotated[int, Field(ge=0)]
    action: Literal["replace", "refund", "voucher", "wait_and_recheck"]
    override_code: OverrideCode | None = None
    override_note: Annotated[str, Field(max_length=500)] | None = None


class ResolutionVerification(StrictBody):
    generation: Annotated[int, Field(ge=0)]
    claim_type: Literal["damaged", "wrong_item", "missing_item"]
    photo_reference: Annotated[str, Field(min_length=1, max_length=128)] | None = None


class ApprovalPolicyRules(StrictBody):
    actions: Annotated[list[Literal["replace", "refund"]], Field(min_length=1, max_length=2)]
    limit_minor: Annotated[int, Field(ge=1, le=3000)]
    undo_minutes: Annotated[int, Field(ge=1, le=60)]
    daily_count: Annotated[int, Field(ge=1, le=1000)] = 20
    daily_total_minor: Annotated[int, Field(ge=1, le=1_000_000)] = 30000
    customer_daily_count: Annotated[int, Field(ge=1, le=100)] = 1
    undo_pause_threshold: Annotated[int, Field(ge=1, le=100)] = 3
    hourly_count: Annotated[int, Field(ge=1, le=1000)] = 5


class ApprovalPolicyUpdate(StrictBody):
    mode: Literal["off", "shadow", "on"]
    rules: ApprovalPolicyRules
    expected_version: Annotated[int, Field(ge=0)]
    override_reason: Annotated[str, Field(min_length=1, max_length=500)] | None = None


class PolicyUndo(StrictBody):
    override_code: OverrideCode
    override_note: Annotated[str, Field(max_length=500)] | None = None


class ReviewRequest(StrictBody):
    generation: Annotated[int, Field(ge=1)]
    proposal_id: Annotated[str, Field(min_length=1, max_length=128)]
    content_hash: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
    decision: Literal["approve", "reject"]
    override_code: OverrideCode | None = None
    reason: Annotated[str, Field(min_length=1, max_length=500)] | None = None


class ExecutionRequest(StrictBody):
    operation_id: Annotated[str, Field(min_length=1, max_length=128)]


class EscalationRequest(StrictBody):
    override_code: OverrideCode | None = None
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class ShipmentReport(StrictBody):
    report: Annotated[str, Field(min_length=1, max_length=2000)]
    request_id: Annotated[str, Field(min_length=1, max_length=128)]
    expected_generation: Annotated[int, Field(ge=0)]

    @field_validator("report")
    @classmethod
    def bounded_report(cls, value):
        if not value.strip() or len(value.encode("utf-8")) > 2000:
            raise ValueError("Report must contain 1..2000 UTF-8 bytes")
        return value


class ConversationSelection(StrictBody):
    case_id: Annotated[str, Field(min_length=1, max_length=128)] | None


class CopilotCheck(StrictBody):
    request_id: Annotated[str, Field(min_length=1, max_length=96)]


class SendDraft(StrictBody):
    case_id: Annotated[str, Field(min_length=1, max_length=128)]
    content_hash: Annotated[str, Field(min_length=64, max_length=64, pattern="^[0-9a-f]{64}$")]


class SendDrafts(StrictBody):
    drafts: Annotated[list[SendDraft], Field(min_length=1, max_length=10)]


class ConversationMessage(StrictBody):
    message: Annotated[str, Field(min_length=1, max_length=2000)]
    request_id: Annotated[str, Field(min_length=1, max_length=128)]

    @field_validator("message")
    @classmethod
    def bounded_message(cls, value):
        if not value.strip() or len(value.encode("utf-8")) > 2000:
            raise ValueError("Message exceeds bound")
        return value


def create_app(
    engine=None,
    *,
    password=None,
    username=None,
    store_id=None,
    origins=None,
    staff_investigation_mode=None,
    intake_resolver=None,
    intake_transport=None,
    staff_accounts=None,
    demo_clock=None,
    conversation_router=None,
    customer_accounts=None,
    customer_router=None,
    action_adapter=None,
    intake_extractor=None,
):
    from decisionops.agents.investigation_worker import MODES
    from decisionops.llm.profiles import role_model, validate as validate_profile
    from decisionops.llm.public_bedrock import local_bedrock, public_demo, public_models

    public = public_demo()
    from decisionops.net.safe_http import refuse_local_receiver_in_public

    refuse_local_receiver_in_public()
    local_live = local_bedrock()
    bedrock = public_models() or local_live
    if bedrock:
        validate_profile()
    if public:
        staff_investigation_mode = "llm" if public_models() else "rules"

    staff_investigation_mode = staff_investigation_mode or os.environ.get(
        "COMMERCE_STAFF_INVESTIGATION_MODE", "rules"
    )
    if local_live:
        staff_investigation_mode = "llm"
    if staff_investigation_mode not in MODES:
        raise ValueError("Unknown staff investigation mode")
    model = None
    model_name = None
    copilot_model = None
    if staff_investigation_mode == "llm":
        if any(
            adapter is not None
            for adapter in (action_adapter, conversation_router, customer_router)
        ):
            raise ValueError("LLM mode uses the configured model")
        from decisionops.agents.observability import model_trace_config, traced_turn
        from decisionops.llm.model import ChatModel

        model = role_model() if bedrock else ChatModel.from_environment()
        model_name = model.model
        # The Copilot's own model chain: Devstral first (owner decision, see docs/plan/PROGRESS.md), then Nova Micro,
        # then its fixed wording. The other roles (investigations, the staff assistant) keep their models.
        copilot_model = FallbackModel([role_model("large"), model]) if bedrock else model

        def route_with_metrics(request):
            from decisionops.chat.calibration import VARIANTS, admit, reference, routing_profile

            role = request["role"]
            profile = routing_profile(model_name, role)
            with traced_turn("Message routing"):
                config = model_trace_config(
                    node="worker", model=model_name if bedrock else f"ollama/{model_name}"
                )
                if profile is None:
                    return model.route(request, config=config)
                try:
                    reply = model.route(
                        request, config=config, guidance=VARIANTS[profile["variant"]]
                    )
                except (ValueError, TypeError, TimeoutError):
                    return {"kind": "clarify"}
            return {
                "kind": admit(
                    reply["kind"],
                    reference(role, request["message"]),
                    profile["estimates"],
                    profile["threshold"],
                )
            }

        action_adapter = ModelActionAdapter(route_with_metrics, timeout_seconds=5, fallback=bedrock)
    if action_adapter is not None:
        if conversation_router is not None or customer_router is not None:
            raise ValueError("Configure one action adapter")
        conversation_router = action_adapter.staff()
        customer_router = action_adapter.customer()

    def write_insight(instruction, features, schema):
        from decisionops.agents.observability import model_trace_config, traced_turn

        with traced_turn("Case insight"):
            return model.extract_json(
                instruction,
                features,
                schema,
                timeout=4.5,
                config=model_trace_config(node="worker", model=f"{model.provider}/{model.model}"),
            )

    judgement_enabled = local_live or os.environ.get("COMMERCE_JUDGEMENT_ENABLED") == "1"
    judgement_model = judgement_large = None
    larger_model = os.environ.get("COMMERCE_JUDGEMENT_LARGE_MODEL")
    if judgement_enabled and bedrock and model:
        judgement_model = model
        judgement_large = role_model("large")
    elif judgement_enabled and model and model.provider == "ollama":
        from decisionops.llm.model import ChatModel

        judgement_model = ChatModel.from_environment(
            provider="ollama", model=model.model, temperature=0.35
        )
        if larger_model:
            judgement_large = ChatModel.from_environment(provider="ollama", model=larger_model)
    insight_writer = write_insight if model else None
    session_mode = (
        "bedrock"
        if bedrock and model_name
        else "local_llm"
        if model_name
        else "fictional_store_rules"
    )
    password = password if password is not None else os.environ.get("COMMERCE_STAFF_PASSWORD", "")
    username = username or os.environ.get("COMMERCE_STAFF_USERNAME", "operator")
    store_id = store_id or os.environ.get("COMMERCE_STORE_ID", "demo-store")
    origins = (
        origins
        if origins is not None
        else set(
            os.environ.get("COMMERCE_ORIGINS", "http://127.0.0.1:8080,http://localhost:8080").split(
                ","
            )
        )
    )
    local_demo_passwords = os.environ.get("COMMERCE_LOCAL_DEMO_PASSWORDS") == "1"

    def valid_password(value):
        return len(value) >= 16 or (local_demo_passwords and value == "12345")

    if not public and (not valid_password(password) or not 1 <= len(username) <= 128):
        raise ValueError(
            "Configure a staff password of at least 16 characters and a bounded username before startup"
        )
    accounts = {username: {"password": password, "role": "approver"}} if not public else {}
    staff_accounts = dict(staff_accounts or {}) if not public else {}
    helper_password = os.environ.get("COMMERCE_HELPER_PASSWORD")
    if helper_password and not public:
        staff_accounts.setdefault("staff", {"password": helper_password, "role": "staff"})
    for name, account in staff_accounts.items():
        if (
            name == username
            or not 1 <= len(name) <= 128
            or account.get("role") not in ("staff", "approver")
            or not valid_password(account.get("password", ""))
        ):
            raise ValueError("Invalid local staff account")
        accounts[name] = dict(account)
    owned = engine is None
    registry = None
    if public:
        from decisionops.api.sandbox import STAFF_ACTOR, VisitorEngine
        from decisionops.store.sandbox import STORE_ID, SandboxRegistry, sandbox_control_engine

        store_id = STORE_ID
        registry = SandboxRegistry(engine if engine is not None else sandbox_control_engine())
        accounts = {STAFF_ACTOR: {"role": "approver"}}
        engine = VisitorEngine()
    else:
        engine = engine or database_engine()

    @asynccontextmanager
    async def lifespan(app):
        from starlette.concurrency import run_in_threadpool

        try:
            if registry is not None:
                await run_in_threadpool(registry.initialize)
            yield
        finally:
            if owned:
                (registry.engine if registry else engine).dispose()

    # Fail at startup, not on the first request, when a file the app reads is missing.
    from decisionops import runtime_config

    runtime_config.validate()
    app = FastAPI(
        title="DecisionOps Commerce",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    basic = HTTPBasic(auto_error=False)

    def private_staff(credentials: HTTPBasicCredentials | None = Depends(basic)):
        if credentials is None:
            raise HTTPException(
                401,
                "Authentication required",
                headers={"WWW-Authenticate": 'Basic realm="Commerce"'},
            )
        account = accounts.get(credentials.username)
        user_ok = account is not None
        password_ok = hmac.compare_digest(
            credentials.password.encode(), (account["password"] if account else password).encode()
        )
        if not (user_ok and password_ok):
            raise HTTPException(
                401,
                "Invalid staff credentials",
                headers={"WWW-Authenticate": 'Basic realm="Commerce"'},
            )
        return credentials.username

    def visitor_staff():
        return STAFF_ACTOR

    staff = visitor_staff if public else private_staff

    def approver(actor: str = Depends(staff)):
        if accounts[actor]["role"] != "approver":
            raise HTTPException(403, "Approver permission required")
        return actor

    def mutation(request: Request):
        if (
            request.headers.get("content-type", "").lower().split(";", 1)[0].strip()
            != "application/json"
        ):
            raise HTTPException(415, "Use application/json")
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            raise HTTPException(403, "Origin is not permitted")

    if registry is not None:
        from decisionops.api.public_status import make_status_router
        from decisionops.api.sandbox import install as install_sandbox

        install_sandbox(app, registry, mutation)
        app.include_router(make_status_router())

    @app.middleware("http")
    async def private_responses(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @contextmanager
    def transaction(readonly=False, snapshot=False):
        with engine.connect() as connection:
            if snapshot:
                # One consistent view for a multi-query read that races the worker's writes.
                connection = connection.execution_options(isolation_level="REPEATABLE READ")
            elif not readonly:
                connection = connection.execution_options(isolation_level="READ COMMITTED")
            with connection.begin():
                if readonly:
                    connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                connection.exec_driver_sql("SET LOCAL statement_timeout='5s'")
                yield connection

    def authorize_order(connection, order_id, lock=False):
        query = sa.select(db.orders.c.id).where(
            sa.and_(db.orders.c.id == order_id, db.orders.c.store_id == store_id)
        )
        if lock:
            query = query.with_for_update()
        found = connection.execute(query).first()
        if not found:
            raise HTTPException(404, "Order not found")

    def authorize_case(connection, case_id, lock=False):
        query = sa.select(db.cases.c.order_id).where(db.cases.c.id == case_id)
        if lock:
            query = query.with_for_update()
        order = connection.execute(query).scalar_one_or_none()
        if order is None:
            raise HTTPException(404, "Case not found")
        authorize_order(connection, order, lock)

    @app.exception_handler(SQLAlchemyError)
    @app.exception_handler(PsycopgError)
    async def unavailable(request, error):
        return JSONResponse(
            status_code=503,
            content={"detail": "Database unavailable. Check PostgreSQL readiness and migrations."},
        )

    @app.exception_handler(ModelUnavailable)
    async def model_unavailable(request, error):
        return JSONResponse(
            status_code=503,
            content={"detail": "Local assistant unavailable. Check the model and try again."},
        )

    @app.exception_handler(ValueError)
    async def conflict(request, error):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    split_health_probes = os.environ.get("COMMERCE_SPLIT_HEALTH_PROBES") == "1"

    @app.get("/ready")
    def readiness():
        from decisionops import runtime_config
        from decisionops.store.schema_readiness import validate_readiness, SchemaNotReady

        try:
            runtime_config.validate()
        except runtime_config.RuntimeConfigError:
            raise HTTPException(503, "Runtime configuration is missing or invalid") from None
        try:
            if registry is not None:
                if not registry.ready():
                    raise SchemaNotReady("Sandbox registry is unavailable")
            else:
                with transaction(True) as connection:
                    validate_readiness(connection)
        except SchemaNotReady:
            raise HTTPException(
                503,
                "Business schema is not ready for this release; check migrations and schema compatibility",
            ) from None
        return {"status": "ready", "mode": session_mode}

    @app.get("/health")
    def health():
        if split_health_probes:
            return {"status": "live"}
        return readiness()

    router = APIRouter(prefix="/api", dependencies=[Depends(staff)])

    demo_reset_enabled = (
        not public
        and store_id == "demo-store"
        and os.environ.get("COMMERCE_ENABLE_DEMO_RESET") == "1"
    )

    @router.get("/demo-data")
    def demo_data_status(actor: str = Depends(staff)):
        if not demo_reset_enabled:
            raise HTTPException(404, "Demo data controls are unavailable.")
        from decisionops.store.demo_data import status

        with transaction(readonly=True) as connection:
            return {**status(connection), "can_reset": accounts[actor]["role"] == "approver"}

    @router.post("/demo-data/reset", dependencies=[Depends(mutation)])
    def reset_demo_data(actor: str = Depends(approver)):
        if not demo_reset_enabled:
            raise HTTPException(404, "Demo data controls are unavailable.")
        from decisionops.store.demo_data import reset

        try:
            with transaction() as connection:
                return reset(connection, engine)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    @router.get("/session")
    def session(actor: str = Depends(staff)):
        return {
            "username": actor,
            "store_id": store_id,
            "mode": session_mode,
            "role": accounts[actor]["role"],
        }

    @router.get("/deliveries")
    def delivery_report():
        from decisionops.store.delivery import report

        with transaction(True) as c:
            return report(c, store_id, demo_clock() if demo_clock else None)

    @router.get("/exceptions")
    def exception_queue():
        from decisionops.store.delivery import queue

        with transaction(True) as c:
            return queue(c, store_id, demo_clock() if demo_clock else None)

    @router.post("/conversations", status_code=201, dependencies=[Depends(mutation)])
    def conversation_create(body: StrictBody, actor: str = Depends(staff)):
        from decisionops.chat.staff import create

        with transaction() as c:
            return create(c, actor, store_id)

    def conversation_owned(c, identity, actor, *, lock=True):
        from decisionops.chat.staff import owned

        found = owned(c, identity, actor, store_id, lock=lock)
        if found is None:
            raise HTTPException(404, "Conversation not found")
        return found

    @router.post("/conversations/{identity}/select", dependencies=[Depends(mutation)])
    def conversation_select(
        identity: str, body: ConversationSelection, actor: str = Depends(staff)
    ):
        from decisionops.chat.staff import select

        with transaction() as c:
            conversation = conversation_owned(c, identity, actor)
            if body.case_id:
                authorize_case(c, body.case_id)
            return select(c, conversation, body.case_id)

    @router.post("/conversations/{identity}/messages", dependencies=[Depends(mutation)])
    def conversation_message(
        identity: str, body: ConversationMessage, request: Request, actor: str = Depends(staff)
    ):
        from decisionops.chat.stream import CONTENT_TYPE, stream_reply
        from decisionops.chat.staff import message

        def reply(progress=None):
            with transaction() as c:
                conversation = conversation_owned(c, identity, actor)
                if conversation["selected_case_id"]:
                    authorize_case(c, conversation["selected_case_id"])
                return message(
                    c,
                    engine,
                    conversation,
                    body.message,
                    body.request_id,
                    staff_investigation_mode,
                    router=conversation_router,
                    now=demo_clock() if demo_clock else None,
                    model=model_name,
                    insight_writer=insight_writer,
                    assistant=model.extract_json if model else None,
                    progress=progress,
                )

        if CONTENT_TYPE in request.headers.get("accept", ""):
            with transaction(True) as c:
                conversation_owned(c, identity, actor, lock=False)
            return stream_reply(
                reply, progress="Checking your delivery question", live=model is not None
            )
        return reply()

    @router.post("/conversations/{identity}/copilot", dependencies=[Depends(mutation)])
    def copilot_message(
        identity: str, body: ConversationMessage, request: Request, actor: str = Depends(staff)
    ):
        from decisionops.chat import copilot
        from decisionops.chat.stream import CONTENT_TYPE, stream_reply

        def reply(progress=None):
            with transaction() as c:
                conversation = conversation_owned(c, identity, actor)
                if conversation["selected_case_id"]:
                    authorize_case(c, conversation["selected_case_id"])
                return copilot.message(
                    c,
                    engine,
                    conversation,
                    body.message,
                    body.request_id,
                    role=accounts[actor]["role"],
                    mode=staff_investigation_mode,
                    model_name=model_name,
                    reply_model=copilot_model.model if copilot_model else None,
                    extract=copilot_model.extract_json if copilot_model else None,
                    now=demo_clock() if demo_clock else None,
                    progress=progress,
                )

        if CONTENT_TYPE in request.headers.get("accept", ""):
            with transaction(True) as c:
                conversation_owned(c, identity, actor, lock=False)
            return stream_reply(reply, progress="Reading your request", live=True)
        return reply()

    @router.get("/copilot/context")
    def copilot_context(actor: str = Depends(staff)):
        from decisionops.store.approval_settings import current

        with transaction(True) as c:
            policy = current(c, store_id)
        return {
            "username": actor,
            "role": accounts[actor]["role"],
            "store_id": store_id,
            "store_name": "Maison Paris" if store_id == "demo-store" else store_id,
            "policy_mode": policy["mode"],
            "trace_url": os.environ.get("COMMERCE_TRACE_URL") or None,
            # Only a manager, and only on a store whose owner controls it (never a visitor sandbox).
            "integrations": accounts[actor]["role"] == "approver" and not public,
        }

    @router.get("/copilot/queue")
    def copilot_queue(actor: str = Depends(staff)):
        """The workspace queue: open cases and the ones resolved this week, one status chip each. Read-only."""
        from decisionops.chat import cards

        with transaction(True, snapshot=True) as c:
            now = demo_clock() if demo_clock else None
            return cards.queue_view(c, store_id, now)

    @router.get("/copilot/cases/{case_id}")
    def copilot_case(case_id: str, actor: str = Depends(staff)):
        from decisionops.chat import cards, copilot

        with transaction(True, snapshot=True) as c:
            authorize_case(c, case_id)
            now = demo_clock() if demo_clock else None
            return {
                "activity": copilot.activity(c, case_id),
                "cards": copilot.case_cards(c, store_id, case_id, accounts[actor]["role"], now=now),
                # Drafts the workspace shows beside the case: a reply built from the case's records, a carrier claim
                # once the replacement exists. Read-only; sending is the person's own press.
                "drafts": cards.reply_drafts(c, store_id, [case_id])
                + cards.claim_drafts(c, store_id, [case_id]),
            }

    @router.post(
        "/copilot/cases/{case_id}/check-missing",
        status_code=202,
        dependencies=[Depends(mutation)],
    )
    def copilot_check_missing(case_id: str, body: CopilotCheck, actor: str = Depends(staff)):
        from decisionops.chat import copilot

        try:
            with transaction() as c:
                authorize_case(c, case_id, True)
                return copilot.check_missing(c, engine, store_id, case_id, body.request_id, actor)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    @router.post("/copilot/send-drafts", dependencies=[Depends(mutation)])
    def copilot_send_drafts(body: SendDrafts, actor: str = Depends(staff)):
        """ "Send all": a person presses it. Each draft is sent only if it still says what they saw."""
        from decisionops.chat import handback

        with transaction() as c:
            return {
                "results": handback.send_checked(
                    c, store_id, actor, [draft.model_dump() for draft in body.drafts]
                )
            }

    @router.get("/copilot/batches/{batch_id}")
    def copilot_batch(batch_id: str, actor: str = Depends(staff)):
        from decisionops.chat import copilot

        try:
            with transaction() as c:
                return copilot.batch_card(
                    c, store_id, batch_id=batch_id, now=demo_clock() if demo_clock else None
                )
        except LookupError:
            raise HTTPException(404, "Batch not found") from None

    @router.get("/intakes")
    def pending_intakes(after: Annotated[str | None, Query(max_length=128)] = None):
        table = db.customer_intakes
        with transaction(True) as connection:
            rows = connection.execute(
                sa.select(table.c.id, table.c.message, table.c.state)
                .where(
                    table.c.store_id == store_id,
                    table.c.id > after if after else sa.true(),
                    sa.or_(
                        table.c.state["phase"]
                        .as_string()
                        .in_(("staff_read_bound", "staff_read_unbound")),
                        table.c.state["needs_staff_reading"].as_boolean().is_(True),
                    ),
                )
                .order_by(table.c.id)
                .limit(50)
            ).mappings()
            return [
                {
                    "id": row["id"],
                    "message": row["message"],
                    "finding": row["state"]["finding"],
                    "finding_source": row["state"].get("finding_source"),
                    "clarification": row["state"].get("answer", {}).get("message"),
                    "refined_finding": row["state"].get("refined_finding"),
                    "phase": row["state"]["phase"],
                    "scope": row["state"].get("scope"),
                    "case_id": row["state"].get("case_id"),
                }
                for row in rows
            ]

    @router.get("/orders")
    def orders():
        with transaction(True) as connection:
            result = []
            customer_names = db.customer_orders.join(
                db.customers,
                sa.and_(
                    db.customer_orders.c.customer_id == db.customers.c.id,
                    db.customer_orders.c.store_id == db.customers.c.store_id,
                ),
            )
            query = (
                sa.select(db.orders, db.customers.c.display_name.label("customer_name"))
                .select_from(
                    db.orders.outerjoin(
                        customer_names,
                        sa.and_(
                            db.orders.c.id == db.customer_orders.c.order_id,
                            db.orders.c.store_id == db.customer_orders.c.store_id,
                        ),
                    ),
                )
                .where(db.orders.c.store_id == store_id)
                .order_by(db.orders.c.id)
                .limit(100)
            )
            for row in connection.execute(query).mappings():
                lines = [
                    dict(item)
                    for item in connection.execute(
                        sa.select(db.order_lines).where(db.order_lines.c.order_id == row["id"])
                    ).mappings()
                ]
                shipments = [
                    dict(item)
                    for item in connection.execute(
                        sa.select(db.shipments).where(db.shipments.c.order_id == row["id"])
                    ).mappings()
                ]
                result.append(
                    {
                        "id": row["id"],
                        "display_number": row["display_number"],
                        "currency": row["currency"],
                        "customer_name": row["customer_name"],
                        "lines": lines,
                        "shipments": shipments,
                    }
                )
        return result

    @router.get("/cases")
    def cases():
        with transaction(True) as connection:
            query = (
                sa.select(db.cases)
                .join(db.orders, db.cases.c.order_id == db.orders.c.id)
                .where(db.orders.c.store_id == store_id)
                .order_by(db.cases.c.updated_at.desc(), db.cases.c.id)
                .limit(100)
            )
            return [dict(row) for row in connection.execute(query).mappings()]

    @router.post("/cases", status_code=201, dependencies=[Depends(mutation)])
    def create_case(body: CaseRequest):
        with transaction() as connection:
            authorize_order(connection, body.order_id, True)
            result = open_case(connection, AssessmentRequest(**body.model_dump()))
        return result

    @router.get("/policies/v2/{clause_id}", response_class=PlainTextResponse)
    def versioned_policy_clause(clause_id: str):
        from decisionops.store.policy_search import get_policy_clause

        if not 1 <= len(clause_id) <= 160:
            raise HTTPException(404, "Policy clause not found")
        with transaction(True) as connection:
            clause = get_policy_clause(connection, clause_id, store_id=store_id)
        if clause is None:
            raise HTTPException(404, "Policy clause not found")
        return PlainTextResponse(f"{clause.title} · {clause.clause_id}\n\n{clause.text}\n")

    @router.get("/policies/{document}/{section}", response_class=PlainTextResponse)
    def policy_clause(document: str, section: str):
        from decisionops.store.policy_citations import DEMO_POLICY, get_clause

        clause = get_clause(document, section) if store_id == DEMO_POLICY["store_id"] else None
        if clause is None:
            raise HTTPException(404, "Policy clause not found")
        return PlainTextResponse(
            f"Policy §{clause.section} · {clause.title}\n\n{clause.text}\n",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @router.get("/cases/{case_id}")
    def case_detail(case_id: str):
        with transaction(True) as connection:
            authorize_case(connection, case_id)
            result = show_case(connection, case_id)
            parcel = (
                connection.execute(
                    sa.select(db.delivery_parcels).where(
                        sa.and_(
                            db.delivery_parcels.c.shipment_id == result["request"]["shipment_id"],
                            db.delivery_parcels.c.store_id == store_id,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            result["delivery"] = None
            if parcel:
                from decisionops.store.delivery import timeline

                result["delivery"] = {
                    **dict(parcel),
                    "carrier_events": timeline(connection, store_id, parcel["shipment_id"]),
                }
            job = (
                connection.execute(
                    sa.select(
                        db.jobs.c.id, db.jobs.c.status, db.jobs.c.action, db.jobs.c.error_kind
                    )
                    .where(db.jobs.c.case_id == case_id)
                    .order_by(db.jobs.c.created_at.desc(), db.jobs.c.id)
                    .limit(1)
                )
                .mappings()
                .one_or_none()
            )
            result["latest_job"] = dict(job) if job else None
            result["assessment"] = None
            if result["investigation_id"]:
                result["assessment"] = connection.execute(
                    sa.select(db.investigations.c.assessment).where(
                        db.investigations.c.id == result["investigation_id"]
                    )
                ).scalar_one()
            operation = connection.execute(
                sa.select(db.operations.c.id).where(db.operations.c.case_id == case_id)
            ).scalar_one_or_none()
            result["operation"] = reconcile(connection, operation) if operation else None
            result["policy_confirmation"] = None
            if result["approval_id"]:
                pending = (
                    connection.execute(
                        sa.select(
                            db.policy_confirmations.c.due_at, db.policy_confirmations.c.status
                        ).where(db.policy_confirmations.c.review_id == result["approval_id"])
                    )
                    .mappings()
                    .one_or_none()
                )
                result["policy_confirmation"] = dict(pending) if pending else None
            from decisionops.agents.investigation_worker import view
            from decisionops.store.policy_citations import cite_assessment

            result["shipment_investigation"] = view(
                connection, case_id, include_policy_citation=True
            )
            investigation = result["shipment_investigation"]
            if investigation and not investigation.get("historical"):
                result["policy_check"] = investigation.pop("policy_check", None)
            else:
                result["policy_check"] = cite_assessment(
                    connection, result["assessment"] or {}, result["request"]["items"]
                )
            if (
                investigation
                and not investigation.get("historical")
                and (investigation["state"] == "active" or not result["assessment"])
            ):
                result["assessment"] = {
                    "facts": investigation["facts"],
                    "decision": {
                        "unknowns": investigation["unknowns"],
                        "blockers": investigation["blockers"],
                        "status": "needs_review",
                    },
                    "read_tools": [],
                }
            if (
                investigation
                and not investigation.get("historical")
                and investigation["state"] == "active"
            ):
                result["latest_job"] = {
                    "id": investigation["id"],
                    "status": investigation["job_status"],
                    "action": "shipment_investigation",
                    "error_kind": None,
                }
        return result

    class CustomerReplyRequest(StrictBody):
        message: Annotated[str, Field(min_length=1, max_length=1000)]
        request_id: Annotated[str, Field(min_length=1, max_length=128)]
        conflict_question: bool = False

    @router.post("/cases/{case_id}/customer-messages", dependencies=[Depends(mutation)])
    @router.post("/cases/{case_id}/customer-replies", dependencies=[Depends(mutation)])
    def case_customer_reply(case_id: str, body: CustomerReplyRequest, actor: str = Depends(staff)):
        from decisionops.chat.customer_updates import send_staff_reply

        with transaction() as connection:
            try:
                return send_staff_reply(
                    connection,
                    store_id,
                    case_id,
                    body.message,
                    body.request_id,
                    actor,
                    conflict_question=body.conflict_question,
                )
            except LookupError:
                raise HTTPException(404, "No customer conversation is attached") from None

    @router.get("/approval-policy")
    def approval_policy_settings(actor: str = Depends(approver)):
        from decisionops.store import approval_brakes
        from decisionops.store.approval_settings import current, shadow_report

        with transaction(readonly=True) as connection:
            return {
                "policy": current(connection, store_id),
                "shadow": shadow_report(connection, store_id),
                "notices": approval_brakes.notices(connection, store_id),
            }

    @router.post("/approval-policy", dependencies=[Depends(mutation)])
    def update_approval_policy(body: ApprovalPolicyUpdate, actor: str = Depends(approver)):
        from decisionops.store.approval_settings import save

        with transaction() as connection:
            return save(
                connection,
                store_id,
                actor,
                body.mode,
                body.rules.model_dump(),
                body.expected_version,
                override_reason=body.override_reason,
            )

    @router.post("/cases/{case_id}/policy-undo", dependencies=[Depends(mutation)])
    def undo_policy_approval(case_id: str, body: PolicyUndo, actor: str = Depends(staff)):
        from decisionops.store.approval_automation import cancel_approval

        with transaction() as connection:
            authorize_case(connection, case_id)
            cancel_approval(
                connection,
                store_id,
                case_id,
                actor,
                override_code=body.override_code,
                override_note=body.override_note,
            )
            return {"status": "cancelled"}

    class CarrierNoteRead(StrictBody):
        source_id: Annotated[str, Field(min_length=1, max_length=64)]
        generation: Annotated[int, Field(ge=0)]

    @router.post("/cases/{case_id}/carrier-note-findings", dependencies=[Depends(mutation)])
    def extract_carrier_note(case_id: str, body: CarrierNoteRead, actor: str = Depends(staff)):
        from decisionops.domain.model_evidence import read_carrier_note
        from decisionops.store.carrier_findings import load_note, save_findings

        if model is None or model.provider not in {"ollama", "bedrock"}:
            raise HTTPException(503, "No model is available to read carrier notes")
        with transaction(readonly=True) as connection:
            authorize_case(connection, case_id)
            try:
                note = load_note(connection, case_id, body.source_id)
            except LookupError:
                raise HTTPException(404, "Carrier note not found for this case") from None
        try:
            findings = read_carrier_note(model, note, source_id=body.source_id, threshold=0.8)
        except (ValueError, TimeoutError):
            raise HTTPException(503, "The model could not read this carrier note") from None
        with transaction() as connection:
            authorize_case(connection, case_id)
            return save_findings(
                connection, case_id, body.generation, body.source_id, note, findings, actor
            )

    @router.get("/cases/{case_id}/evidence-images")
    def case_evidence_images(case_id: str, actor: str = Depends(staff)):
        with transaction(readonly=True) as connection:
            authorize_case(connection, case_id)
            table = db.evidence_images
            rows = connection.execute(
                sa.select(
                    table.c.id,
                    table.c.source,
                    table.c.kind,
                    table.c.created_at,
                    db.visual_evidence.c.id.label("read_id"),
                )
                .outerjoin(db.visual_evidence, db.visual_evidence.c.image_id == table.c.id)
                .where(table.c.store_id == store_id, table.c.case_id == case_id)
                .order_by(table.c.created_at, table.c.id)
            ).mappings()
            return {
                "images": [
                    {
                        "id": row["id"],
                        "source": row["source"],
                        "kind": row["kind"],
                        "read": row["read_id"] is not None,
                        "created_at": row["created_at"].isoformat(),
                    }
                    for row in rows
                ]
            }

    @router.get("/cases/{case_id}/evidence-images/{image_id}")
    def case_evidence_image(case_id: str, image_id: str, actor: str = Depends(staff)):
        import base64

        from decisionops.domain import evidence_images

        with transaction(readonly=True) as connection:
            authorize_case(connection, case_id)
            image = evidence_images.read_image(connection, store_id, image_id)
            if image is None or image["case_id"] != case_id:
                raise HTTPException(404, "Case image not found")
            return {
                "encoded": base64.b64encode(bytes(image["content"])).decode("ascii"),
                "media_type": image["media_type"],
            }

    @router.post("/cases/{case_id}/ask-customer-photo", dependencies=[Depends(mutation)])
    def ask_customer_photo(case_id: str, actor: str = Depends(staff)):
        from decisionops.store import photo_requests

        with transaction() as connection:
            authorize_case(connection, case_id, True)
            try:
                return photo_requests.request_photo(connection, store_id, case_id, actor)
            except LookupError:
                raise HTTPException(404, "No customer conversation is attached") from None

    @router.get("/cases/{case_id}/visual-evidence/{source_id}")
    def case_evidence_preview(case_id: str, source_id: str, actor: str = Depends(staff)):
        import base64

        with transaction(readonly=True) as connection:
            authorize_case(connection, case_id)
            preview = connection.scalar(
                sa.select(db.visual_evidence.c.preview).where(
                    db.visual_evidence.c.case_id == case_id, db.visual_evidence.c.id == source_id
                )
            )
            if preview is None:
                raise HTTPException(404, "Case attachment not found")
            return {"encoded": base64.b64encode(preview).decode("ascii")}

    class CarrierClaimFile(StrictBody):
        content_hash: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]

    @router.get("/operations/insights")
    def delivery_insights(actor: str = Depends(staff)):
        from decisionops.agents.weekly_summary import summarize
        from decisionops.store.delivery_insights import report

        with transaction(readonly=True) as connection:
            facts = report(connection, store_id, demo_clock() if demo_clock else None)
        return {**facts, "summary": summarize(facts, insight_writer)}

    @router.get("/operations")
    def operations(actor: str = Depends(staff)):
        from decisionops.store.operations_metrics import report

        with transaction(readonly=True) as connection:
            return report(connection, store_id)

    @router.post("/operations/sweep", dependencies=[Depends(mutation)])
    def sweep_now(body: StrictBody, actor: str = Depends(staff)):
        from decisionops.store.scheduled_sweep import run

        with transaction() as connection:
            return run(
                connection, engine, store_id, staff_investigation_mode, model_name, force=True
            )

    @router.get("/cases/{case_id}/carrier-claim")
    def carrier_claim(case_id: str, actor: str = Depends(staff)):
        from decisionops.store.carrier_claims import claim_view

        with transaction(readonly=True) as connection:
            authorize_case(connection, case_id)
            return claim_view(connection, store_id, case_id)

    @router.post("/cases/{case_id}/carrier-claim", dependencies=[Depends(mutation)])
    def submit_carrier_claim(case_id: str, body: CarrierClaimFile, actor: str = Depends(staff)):
        from decisionops.store.carrier_claims import file_claim

        with transaction() as connection:
            authorize_case(connection, case_id)
            return file_claim(connection, store_id, case_id, body.content_hash, actor)

    @router.get("/cases/{case_id}/resolution-options")
    def resolution_options(case_id: str, actor: str = Depends(staff)):
        from decisionops.domain.cases import clock
        from decisionops.domain.read_tools import read_assessment
        from decisionops.domain.resolution_evidence import resolution_eligibility
        from decisionops.domain.resolution_ranking import rank_options
        from decisionops.domain.proposals import permitted_resolutions

        with transaction(readonly=True) as connection:
            authorize_case(connection, case_id)
            case = show_case(connection, case_id)
            if case["status"] in {"approved", "executed"}:
                return {"generation": case["generation"], "options": []}
            request = AssessmentRequest(**case["request"])
            now = clock(connection)
            assessment = read_assessment(connection, request, now)
            evidence = resolution_eligibility(connection, request, assessment, now, case_id=case_id)
            choices = permitted_resolutions(assessment, evidence)
            demo_replay = None
            if (
                judgement_enabled
                and demo_reset_enabled
                and os.environ.get("COMMERCE_JUDGEMENT_DEMO") == "1"
            ):
                from decisionops.store.judgement_seed import read_demo_replay

                demo_replay = read_demo_replay(connection, case_id)
            messages = []
            if judgement_enabled and len(choices["allowed"]) > 1:
                messages = list(
                    connection.scalars(
                        sa.select(db.customer_reports.c.message)
                        .where(
                            db.customer_reports.c.store_id == store_id,
                            db.customer_reports.c.case_id == case_id,
                            db.customer_reports.c.order_id == request.order_id,
                            db.customer_reports.c.shipment_id == request.shipment_id,
                        )
                        .order_by(db.customer_reports.c.created_at.desc(), db.customer_reports.c.id)
                        .limit(4)
                    )
                )[::-1]
        if judgement_enabled:
            from uuid import uuid4

            from decisionops.agents.observability import (
                configured_tracer,
                model_trace_config,
                traced_node,
            )
            from decisionops.chat.judgement import judged_recommendation

            trace_id = uuid4().hex
            tracer = configured_tracer()

            def inference(adapter):
                if adapter is None:
                    return None

                def infer(instruction, features, schema, *, timeout):
                    return adapter.extract_json(
                        instruction,
                        features,
                        schema,
                        timeout=timeout,
                        config=model_trace_config(
                            trace_id,
                            tracer=tracer,
                            node="resolution_judgement",
                            attempt=1,
                            model=f"{adapter.provider}/{adapter.model}",
                        ),
                    )

                return infer

            tracer.emit(
                trace_id,
                "start",
                attempt=1,
                case_id=case_id,
                staff_id=actor,
                name="Resolution options",
                input={"surface": "resolution options"},
            )
            with traced_node(tracer, trace_id, 1, "resolution_judgement") as observation:
                actions = [option["action"] for option in choices["allowed"]]
                if demo_replay and set(demo_replay["options"]) == set(actions):
                    from decisionops.domain.judgement_cascade import decision_path

                    recommendation = decision_path(
                        actions, demo_replay["votes"], demo_replay["large"]
                    )
                    recommendation["simulated"] = True
                else:
                    recommendation = judged_recommendation(
                        choices["allowed"],
                        messages,
                        inference(judgement_model),
                        inference(judgement_large),
                    )
                recommendation["provider_cost_usd"] = 0
                observation.update(recommendation)
            tracer.emit(trace_id, "stop", attempt=1, output=recommendation)
            options = rank_options(choices["allowed"])
            options.sort(key=lambda option: option["action"] != recommendation["action"])
            return {
                "generation": case["generation"],
                "options": options,
                "excluded": choices["excluded"],
                "decision_path": recommendation,
            }
        ranker = model.extract_json if model and model.provider == "ollama" else None
        return {
            "generation": case["generation"],
            "options": rank_options(choices["allowed"], ranker),
            "excluded": choices["excluded"],
        }

    @router.post("/cases/{case_id}/resolution-verification", dependencies=[Depends(mutation)])
    def verify_case_resolution(
        case_id: str, body: ResolutionVerification, actor: str = Depends(staff)
    ):
        from decisionops.domain.cases import verify_resolution_claim

        with transaction() as connection:
            authorize_case(connection, case_id, True)
            case = lock_case(connection, case_id)
            if case["generation"] != body.generation:
                raise HTTPException(409, "Case changed. Reload before verifying.")
            if body.photo_reference is not None:
                from decisionops.domain.evidence_images import read_image

                image = read_image(connection, store_id, body.photo_reference)
                if (
                    image is None
                    or image["case_id"] != case_id
                    or image["kind"] != "damage"
                    or image["source"] not in {"customer_photo", "carrier"}
                ):
                    raise HTTPException(
                        422, "Choose a damage photo from the customer or the carrier on this case"
                    )
            return verify_resolution_claim(
                connection, case_id, body.claim_type, actor, photo_reference=body.photo_reference
            )

    @router.post("/cases/{case_id}/resolution-proposal", dependencies=[Depends(mutation)])
    def choose_case_resolution(
        case_id: str, body: ResolutionSelection, actor: str = Depends(staff)
    ):
        from decisionops.domain.cases import investigate_case

        with transaction() as connection:
            authorize_case(connection, case_id, True)
            case = lock_case(connection, case_id)
            if case["generation"] != body.generation or case["status"] in {"approved", "executed"}:
                raise HTTPException(409, "Case changed. Reload before choosing a resolution.")
            return investigate_case(
                connection,
                case_id,
                resolution_action=body.action,
                override_code=body.override_code,
                override_note=body.override_note,
                actor=actor,
            )

    @router.post("/cases/{case_id}/investigate", status_code=202, dependencies=[Depends(mutation)])
    def investigate_case_job(case_id: str, body: StrictBody, actor: str = Depends(staff)):
        with transaction() as connection:
            authorize_case(connection, case_id, True)
            if model_name:
                from decisionops.agents.investigation_worker import enqueue as start

                case = lock_case(connection, case_id)
                run = start(
                    connection,
                    engine,
                    case_id,
                    "Staff requested a case check.",
                    identifier("STAFF-CHECK"),
                    case["generation"],
                    staff_investigation_mode,
                    model=model_name,
                    actor=actor,
                )
                return {"run_id": run["id"], "state": run["state"]}
            result = enqueue(connection, case_id, "investigate")
        result.pop("token", None)
        return result

    @router.post(
        "/cases/{case_id}/shipment-investigation", status_code=202, dependencies=[Depends(mutation)]
    )
    def shipment_investigation(case_id: str, body: ShipmentReport, actor: str = Depends(staff)):
        from decisionops.agents.investigation_worker import enqueue as start

        with transaction() as connection:
            authorize_case(connection, case_id, True)
            result = start(
                connection,
                engine,
                case_id,
                body.report,
                body.request_id,
                body.expected_generation,
                staff_investigation_mode,
                model=model_name,
                actor=actor,
            )
            return {"run_id": result["id"], "state": result["state"]}

    @router.post("/cases/{case_id}/review", dependencies=[Depends(mutation)])
    def review(case_id: str, body: ReviewRequest, actor: str = Depends(approver)):
        from decisionops.agents.checkpoints import CheckpointFailure
        from decisionops.agents.graph import resume_review

        with transaction() as connection:
            authorize_case(connection, case_id, True)
            result = review_case(
                connection,
                case_id,
                body.generation,
                body.proposal_id,
                body.content_hash,
                body.decision,
                actor=actor,
                reason=body.reason,
                override_code=body.override_code,
            )
        try:
            resume_review(engine, result)
        except CheckpointFailure:
            # The review has committed. The execution worker can recover this
            # checkpoint from the exact stored review and confirmation.
            logging.getLogger(__name__).warning("Could not resume reviewed case checkpoint")
        return result

    if not public:
        # Delegated keys, approval links and integrations belong to a store its owner controls.
        # A visitor sandbox has none of them (the owner's showcase store is a separate, private-mode
        # service: see docs/operations.md).
        from decisionops.api import agent_access

        agent_access.install(
            router,
            store_id=store_id,
            transaction=transaction,
            authorize_case=authorize_case,
            approver=approver,
            mutation=mutation,
            engine=engine,
        )

    @router.post("/cases/{case_id}/escalate", dependencies=[Depends(mutation)])
    def escalate(case_id: str, body: EscalationRequest, actor: str = Depends(staff)):
        with transaction() as connection:
            authorize_case(connection, case_id, True)
            result = escalate_case(
                connection, case_id, body.reason, override_code=body.override_code, actor=actor
            )
        return result

    @router.post("/cases/{case_id}/execute", status_code=202, dependencies=[Depends(mutation)])
    def execute_job(case_id: str, body: ExecutionRequest, actor: str = Depends(approver)):
        with transaction() as connection:
            authorize_case(connection, case_id, True)
            result = enqueue(connection, case_id, "execute", body.operation_id)
        result.pop("token", None)
        return result

    @router.get("/jobs/{job_id}")
    def job_detail(job_id: str):
        with transaction(True) as connection:
            exists = connection.execute(
                sa.select(db.jobs.c.id).where(db.jobs.c.id == job_id)
            ).first()
            if not exists:
                raise HTTPException(404, "Job not found")
            result = get_job(connection, job_id)
            authorize_case(connection, result["case_id"])
        result.pop("token", None)
        return result

    from decisionops.api.batches import install as install_batches

    install_batches(
        router,
        transaction=transaction,
        staff=staff,
        mutation=mutation,
        engine=engine,
        store_id=store_id,
        mode=staff_investigation_mode,
        model=model_name,
    )
    app.include_router(router)
    if not public:
        from decisionops.api.v1 import create_v1

        app.mount(
            "/api/v1",
            create_v1(
                engine,
                store_id=store_id,
                mode=staff_investigation_mode,
                model_name=model_name,
                resolver=intake_resolver,
                transport=intake_transport,
            ),
        )
    from decisionops.api.customer import install as install_customer_api

    if not bedrock and model is not None and intake_extractor is None:
        from decisionops.chat.intake import extract_delivery_claim

        def intake_extractor(text):
            return extract_delivery_claim(model, text)

    install_customer_api(
        app,
        transaction=transaction,
        mutation=mutation,
        StrictBody=StrictBody,
        ConversationMessage=ConversationMessage,
        store_id=store_id,
        staff_names=set(accounts),
        accounts=customer_accounts,
        public=public,
        router=customer_router,
        valid_password=valid_password,
        narrator=model.introduction if model else None,
        intake_extractor=intake_extractor,
    )
    web_dist = os.environ.get("COMMERCE_WEB_DIST")
    if web_dist:
        from fastapi.staticfiles import StaticFiles
        from fastapi.responses import FileResponse
        from pathlib import Path

        @app.get("/customer", include_in_schema=False)
        @app.get("/staff", include_in_schema=False)
        @app.get("/copilot", include_in_schema=False)
        def role_entry():
            return FileResponse(Path(web_dist) / "index.html")

        app.mount("/", StaticFiles(directory=web_dist, html=True), name="workspace")
    return app

"""Task-specific durable decision reservations."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import json
import sqlalchemy as sa
from decisionops.agents.contracts import DECISION_LIMIT
from decisionops.store import schema as db
from decisionops.agents import runs as service
from decisionops.domain.cases import clock, identifier
from decisionops.agents.evidence import canonical
from decisionops.domain.proposals import document_hash
from decisionops.agents.policies import PolicyRequest, Action
from decisionops.agents.recommendations import Request, Result, TASK, CONFIG_VERSION, validate


def get(c, call_id, lock=False):
    q = sa.select(db.adaptive_calls).where(db.adaptive_calls.c.id == call_id)
    if lock:
        q = q.with_for_update()
    value = c.execute(q).mappings().one_or_none()
    if value is None:
        raise ValueError("Recommendation not found")
    saved = dict(value)
    if document_hash(saved["request"]) != saved["request_hash"]:
        raise ValueError("Immutable request hash mismatch")
    return saved


def latest(c, run_id):
    value = (
        c.execute(
            sa.select(db.adaptive_calls)
            .where(db.adaptive_calls.c.run_id == run_id)
            .order_by(db.adaptive_calls.c.context_version.desc())
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )
    return dict(value) if value else None


def event(c, call_id, kind, data):
    sequence = (
        c.execute(
            sa.select(sa.func.coalesce(sa.func.max(db.adaptive_call_events.c.sequence), 0)).where(
                db.adaptive_call_events.c.call_id == call_id
            )
        ).scalar_one()
        + 1
    )
    c.execute(
        db.adaptive_call_events.insert().values(
            call_id=call_id,
            sequence=sequence,
            kind=kind,
            data=json.loads(canonical(data)),
            created_at=clock(c),
        )
    )


def request_from(row):
    record = row["request"]
    f = record["features"]
    policy = PolicyRequest(
        record["run_id"],
        record["context_version"],
        f["report"],
        f["observations"],
        tuple(Action.from_record(a) for a in f["allowed_actions"]),
        tuple(f["attempted_tools"]),
        f["remaining_budgets"],
        tuple(f["rejections"]),
    )
    return Request(
        row["id"],
        record["run_id"],
        record["generation"],
        record["case_revision"],
        policy,
        record["configuration"]["mode"],
        record["max_runtime_ms"],
        record["task"],
        record["configuration"].get("session"),
        row["deadline"],
        record["configuration"].get("api"),
    )


def prepare(engine, run_id, fence):
    with service.guarded(engine, run_id, fence) as (c, run, case):
        if run["state"] != "active" or run["pending_token"]:
            raise ValueError("Terminal run or interrupted read; recover explicitly")
        if run["contracts"].get("session"):
            raise ValueError("Historical model sessions cannot reserve new decisions")
        old = latest(c, run_id)
        if old and old["application_status"] == "pending":
            return get(c, old["id"])
        if run["decision_attempts"] >= DECISION_LIMIT:
            raise ValueError("Decision budget exhausted")
        history, steps, _, _, counts = service.snapshot(c, run)
        committed = c.execute(
            sa.select(
                sa.func.coalesce(
                    sa.func.sum(
                        sa.case(
                            (db.adaptive_calls.c.state == "settled", db.adaptive_calls.c.actual_ms),
                            else_=db.adaptive_calls.c.reserved_ms,
                        )
                    ),
                    0,
                )
            ).where(db.adaptive_calls.c.run_id == run_id)
        ).scalar_one()
        now = clock(c)
        maximum = min(
            20000, int((run["deadline"] - now).total_seconds() * 1000), 240000 - committed
        )
        if maximum <= 0:
            raise ValueError("Decision resource budget exhausted")
        mode = run["contracts"]["policy"]
        if old and (
            old["application_status"] == "stale"
            or old["result"]
            and old["result"]["status"] != "success"
        ):
            mode = "fixed"
        initial = service.request_for(run, history, steps, counts, now)
        policy = replace(
            initial,
            context_version=run["context_version"] + 1,
            budgets={**initial.budgets, "decisions": initial.budgets["decisions"] - 1},
        )
        req = Request(
            identifier("AREC"),
            run_id,
            run["generation"],
            run["case_revision"],
            policy,
            mode,
            maximum,
            api=run["contracts"].get("api"),
        )
        req = replace(req, deadline=now + timedelta(milliseconds=maximum))
        if req.api is not None:
            from decisionops.llm.api_decisions import wire_request
            from decisionops.llm.api_accounting import reserve

            wire_request(req)
            reserve(c, req, case["id"])
        record = req.record()
        record.update(
            case_id=case["id"],
            deadline=(now + timedelta(milliseconds=maximum)).isoformat(),
            contract_versions=run["contracts"],
            source_bindings=[o.dependency() for o in history.active()],
        )
        if len(canonical(record).encode()) > 32768:
            raise ValueError("Recommendation request byte cap")
        service.step(
            c,
            run,
            "recommendation_reserved",
            {
                "call_id": req.id,
                "task": TASK,
                "request_hash": document_hash(record),
                "fallback": mode != run["contracts"]["policy"],
                "reserved_ms": maximum,
            },
            decision_attempts=run["decision_attempts"] + 1,
        )
        c.execute(
            db.adaptive_calls.insert().values(
                id=req.id,
                run_id=run_id,
                task=TASK,
                request=record,
                request_hash=document_hash(record),
                context_version=policy.context_version,
                state="reserved",
                reserved_ms=maximum,
                reserved_cost_usd=Decimal("0"),
                pricing_version="api-companion/v1" if req.api else CONFIG_VERSION,
                deadline=now + timedelta(milliseconds=maximum),
                created_at=now,
            )
        )
        event(
            c,
            req.id,
            "reserved",
            {"count": 1, "maximum_ms": maximum, "api_charge_kind": record["api_charge_kind"]},
        )
        return get(c, req.id)


def claim(engine, call_id, fence):
    initial = None
    with service.transaction(engine, readonly=True) as c:
        initial = get(c, call_id)
    with service.guarded(engine, initial["run_id"], fence) as (c, run, case):
        row = get(c, call_id, True)
        if row["state"] != "reserved":
            return None
        if row["context_version"] != run["context_version"] or not service.matches(run, case):
            raise ValueError("Stale dispatch context")
        if clock(c) >= row["deadline"]:
            expire_reserved(c, call_id)
            return None
        c.execute(
            db.adaptive_calls.update()
            .where(db.adaptive_calls.c.id == call_id)
            .values(state="dispatching", dispatch_count=1)
        )
        from decisionops.llm.api_accounting import transition

        transition(c, row, "dispatching")
        event(c, call_id, "dispatching", {"job_id": fence.job_id, "token": fence.token})
        return get(c, call_id)


def settle(c, call_id, result):
    row = get(c, call_id, True)
    result = validate(request_from(row), result)
    if row["state"] != "dispatching":
        if row["state"] == "uncertain":
            event(c, call_id, "late_result_discarded", result.record())
        return row
    from decisionops.llm.api_accounting import transition

    transition(c, row, "settled", result)
    c.execute(
        db.adaptive_calls.update()
        .where(db.adaptive_calls.c.id == call_id)
        .values(
            state="settled",
            actual_ms=result.elapsed_ms,
            actual_cost_usd=Decimal("0"),
            result=result.record(),
        )
    )
    event(
        c,
        call_id,
        "settled",
        {"elapsed_ms": result.elapsed_ms, "api_charge_kind": row["request"]["api_charge_kind"]},
    )
    return get(c, call_id)


def uncertain(c, call_id, reason):
    row = get(c, call_id, True)
    if row["state"] == "dispatching":
        from decisionops.llm.api_accounting import transition

        transition(c, row, "uncertain")
        c.execute(
            db.adaptive_calls.update()
            .where(db.adaptive_calls.c.id == call_id)
            .values(state="uncertain")
        )
        event(c, call_id, "uncertain", {"reason": reason, "reservation_retained": True})
    return get(c, call_id)


def disposition(c, call_id, status):
    row = get(c, call_id, True)
    if row["application_status"] == "pending":
        c.execute(
            db.adaptive_calls.update()
            .where(db.adaptive_calls.c.id == call_id)
            .values(application_status=status)
        )
        if row["request"]["configuration"].get("api"):
            c.execute(
                db.provider_calls.update()
                .where(db.provider_calls.c.run_id == call_id)
                .values(application_status=status)
            )
        event(c, call_id, status, {})
    return get(c, call_id)


def expire_reserved(c, call_id):
    """Known zero work: no dispatch occurred; this is not an uncertain call."""
    row = get(c, call_id, True)
    if row["state"] == "reserved" and clock(c) >= row["deadline"]:
        result = Result(call_id, None, 0, "unavailable", "deadline_before_dispatch")
        from decisionops.llm.api_accounting import transition

        transition(c, row, "settled", result)
        c.execute(
            db.adaptive_calls.update()
            .where(db.adaptive_calls.c.id == call_id)
            .values(
                state="settled", actual_ms=0, actual_cost_usd=Decimal("0"), result=result.record()
            )
        )
        event(c, call_id, "not_dispatched", {"reason": "deadline_before_dispatch", "actual_ms": 0})
    return get(c, call_id)

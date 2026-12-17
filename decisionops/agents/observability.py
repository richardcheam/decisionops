"""Opt-in Langfuse event export. No automatic graph/input/output tracing.

Business code only queues allowlisted metadata; network I/O occurs in one daemon
consumer with a bounded queue. A hung/failed exporter never blocks a case.
"""

import atexit
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone
import os
import json
from queue import Queue, Full
import re
from threading import Thread, current_thread
import time
from urllib.parse import urlsplit

TOOLS = {
    "order_manifest",
    "replacement_policy",
    "payment",
    "fulfilment",
    "carrier_loss",
    "compensation_history",
    "claimant_history",
    "inventory",
    "get_case",
    "find_cases",
    "get_queue",
    "get_weekly_report",
    "get_timeline",
}
NODES = {
    "intake",
    "coordinator",
    "order",
    "shipment",
    "join",
    "worker",
    "staff_assistant_plan",
    "staff_assistant_read",
    "staff_assistant_reply",
}
ROOT_NAMES = {
    "DecisionOps investigation",
    "Copilot turn",
    "Staff assistant turn",
    "Resolution options",
    "Message routing",
    "Case insight",
    "Photo reading",
}
EVENTS = {"start", "resume", "node", "tool", "model", "retry", "fallback", "stop", "failure"}
STATUSES = {
    "active",
    "proposed",
    "review",
    "blocked",
    "success",
    "unavailable",
    "unknown",
    "failed",
    "stale",
    "settled",
    "uncertain",
    "discarded",
    "cancelled",
    "accepted",
    "complete",
    "pending",
    "conflicting",
    "other",
}
REASONS = {
    "unknown_evidence",
    "manual_review",
    "run_deadline",
    "worker_error",
    "worker_stopped",
    "source_changed",
    "context_or_deadline_changed",
    "invalid_committed_evidence",
    "conflicting_records",
    "carrier_unavailable",
    "decision_deadline",
    "read_error",
    "invalid_action",
    "tool_retry",
    "fallback",
    "proposal_ready",
    "established_blocker",
    "stale_evidence",
    "case_changed",
    "public_model_unavailable",
    "other",
}


class SafeTracer:
    def __init__(self, *, enabled=False, sink=None, max_queue=128):
        self.enabled = bool(enabled and sink)
        self.sink = sink
        self.queue = Queue(maxsize=max_queue)
        self.errors = 0
        self.dropped = 0
        if self.enabled:
            self.consumer = Thread(target=self._consume, daemon=True, name="commerce-safe-traces")
            self.consumer.start()

    def emit(self, investigation_id, event, **fields):
        if not self.enabled:
            return
        if (
            event not in EVENTS
            or not isinstance(investigation_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", investigation_id)
        ):
            return
        record = {
            "investigation_id": investigation_id,
            "event": event,
            "time": datetime.now(timezone.utc).isoformat(),
        }
        for key, allowed in (
            ("node", NODES),
            ("tool", TOOLS),
            ("status", STATUSES),
            ("reason", REASONS),
        ):
            value = fields.get(key)
            if isinstance(value, str):
                record[key] = value if value in allowed else "other"
        for key in (
            "attempt",
            "sequence",
            "latency_ms",
            "input_tokens",
            "output_tokens",
            "total_tokens",
        ):
            value = fields.get(key)
            if type(value) is int and 0 <= value <= 1_000_000_000:
                record[key] = value
        costs = fields.get("cost_nanos")
        if (
            isinstance(costs, dict)
            and set(costs) == {"input", "output"}
            and all(
                type(amount) is int and 0 <= amount <= 10_000_000_000 for amount in costs.values()
            )
        ):
            record["cost_nanos"] = costs.copy()
        for key in ("input", "output"):
            if key in fields:
                record[key] = mask_payload(data=fields[key])
        for key in ("case_id", "staff_id"):
            value = fields.get(key)
            if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
                record[key] = value
        for key in ("span_id", "phase"):
            if key in fields:
                record[key] = fields[key]
        if fields.get("name") in ROOT_NAMES:
            record["name"] = fields["name"]
        session = fields.get("session_id")
        if isinstance(session, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,200}", session):
            record["session_id"] = session
        model = fields.get("model")
        if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}", model):
            record["model"] = model
        if current_thread() is self.consumer:
            self.sink(record)
            return
        try:
            self.queue.put_nowait(record)
        except Full:
            self.dropped += 1

    def defer(self, callback):
        if not self.enabled:
            return
        try:
            self.queue.put_nowait(callback)
        except Full:
            self.dropped += 1

    def _consume(self):
        while True:
            record = self.queue.get()
            try:
                if callable(record):
                    record()
                else:
                    self.sink(record)
            except Exception:
                self.errors += 1  # Never log exporter exceptions or credentials.
            finally:
                self.queue.task_done()

    def flush(self, timeout=0.5):
        end = time.monotonic() + timeout
        while self.queue.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.005)
        return not self.queue.unfinished_tasks


class LangfuseSink:
    """Export bounded investigation trees with masked model content."""

    def __init__(self, client):
        self.client = client
        self.attempts = OrderedDict()
        self.live = OrderedDict()
        self.sessions = OrderedDict()
        self.orphans = 0

    def __call__(self, record):
        trace_id = self.client.create_trace_id(seed=record["investigation_id"])
        event = record["event"]
        attempt = record.get("attempt")
        key = (trace_id, attempt)
        # Only a named root may open a trace. Model and tool work, or anything
        # without an attempt, that has no root yet is dropped, never exported alone.
        if attempt is None or (key not in self.attempts and event in {"model", "tool"}):
            self.orphans += 1
            return
        if "session_id" in record:
            self.sessions[trace_id] = record["session_id"]
            if len(self.sessions) > 256:
                self.sessions.popitem(last=False)
        with _session_scope(self.sessions.get(trace_id)):
            self._export(record, trace_id, event, attempt, key)

    def _export(self, record, trace_id, event, attempt, key):
        context = {"trace_id": trace_id}
        if key not in self.attempts:
            root = self.client.start_observation(
                trace_context=context,
                name=record.get("name", "DecisionOps investigation"),
                as_type="chain",
                metadata={
                    key: record[key]
                    for key in ("attempt", "case_id", "staff_id", "session_id")
                    if key in record
                },
            )
            if "input" in record:
                root.update(input=record["input"])
            self.attempts[key] = (root, {}, set())
            if len(self.attempts) > 256:
                _, (expired, _, _) = self.attempts.popitem(last=False)
                expired.end()
        root, branches, seen = self.attempts[key]
        if event == "stop" and "output" in record:
            if ("finished", 0) not in seen:
                root.update(output=record["output"])
                root.end()
                seen.add(("finished", 0))
            return
        root_id = root.id
        self.attempts.move_to_end(key)
        context = {**context, "parent_span_id": root_id}
        if "sequence" in record:
            step_key = (event, record["sequence"])
            if step_key in seen:
                return
            if len(seen) < 1024:
                seen.add(step_key)
        node = record.get("node")
        if node in {"order", "shipment"} and event in {"node", "tool", "model", "retry"}:
            if node not in branches:
                branch = self.client.start_observation(
                    trace_context=context,
                    name=node.capitalize() + " specialist",
                    as_type="agent",
                    input=record.get("input"),
                )
                branches[node] = branch
            context = {**context, "parent_span_id": branches[node].id}
            if event == "node" and record.get("phase") == "end":
                branches[node].update(output=record.get("output"))
                branches[node].end()
        span_type = {"tool": "tool", "model": "generation"}.get(event, "span")
        usage = {
            key: record[field]
            for key, field in (
                ("input", "input_tokens"),
                ("output", "output_tokens"),
                ("total", "total_tokens"),
            )
            if field in record
        }
        costs = record.get("cost_nanos")
        cost_details = (
            {key: value / 1_000_000_000 for key, value in costs.items()} if costs else None
        )
        if cost_details is not None:
            cost_details["total"] = sum(cost_details.values())
        metadata = {k: v for k, v in record.items() if k not in {"input", "output", "cost_nanos"}}
        payload = {key: record[key] for key in ("input", "output") if key in record}
        span_id = record.get("span_id")
        if record.get("phase") == "end" and span_id:
            observation = self.live.pop(span_id, None)
            if observation is not None:
                observation.update(
                    metadata=metadata,
                    usage_details=usage or None,
                    cost_details=cost_details,
                    **payload,
                )
                observation.end()
            return
        names = {
            "tool": "tool: " + record.get("tool", "other"),
            "node": "node: " + record.get("node", "worker"),
            "model": "model: " + record.get("model", "unspecified"),
        }
        payload.setdefault("input", {"event": event, "node": record.get("node")})
        if not span_id:
            payload.setdefault(
                "output",
                {
                    "status": record.get("status"),
                    "reason_code": record.get("reason"),
                },
            )
        observation = self.client.start_observation(
            trace_context=context,
            name=names.get(event, "DecisionOps " + event),
            as_type=span_type,
            metadata=metadata,
            usage_details=usage or None,
            cost_details=cost_details,
            **({"model": record["model"]} if event == "model" and "model" in record else {}),
            **payload,
        )
        if span_id:
            self.live[span_id] = observation
            if len(self.live) > 1024:
                _, expired = self.live.popitem(last=False)
                expired.end()
        else:
            observation.end()


_TRACE_NODE = ContextVar("trace_node", default=None)
_TURN = ContextVar("trace_turn", default=None)


@contextmanager
def _session_scope(session_id):
    if not session_id:
        yield
        return
    from langfuse import propagate_attributes

    with propagate_attributes(session_id=session_id):
        yield


@contextmanager
def traced_turn(
    name, *, session_id=None, case_id=None, staff_id=None, input=None, tracer=None, details=None
):
    """Open the one named root for a model-assisted request; model calls nest under it.

    `details`, a dict the caller fills inside the block, is added to the root's output when it closes.
    """
    trace = tracer if tracer is not None else configured_tracer()
    if not trace.enabled:
        yield None
        return
    trace_id = uuid4().hex
    trace.emit(
        trace_id,
        "start",
        attempt=1,
        name=name,
        session_id=session_id,
        case_id=case_id,
        staff_id=staff_id,
        **({"input": input} if input is not None else {}),
    )
    token = _TURN.set((trace, trace_id))
    outcome = {"outcome": "failed"}
    try:
        yield trace_id
        outcome = {"outcome": "done"}
    finally:
        _TURN.reset(token)
        trace.emit(trace_id, "stop", attempt=1, output={**outcome, **(details or {})})


def current_turn():
    return _TURN.get()


@contextmanager
def traced_node(tracer, run_id, attempt, node, *, input=None):
    trace = tracer if tracer is not None else configured_tracer()
    if not trace.enabled:
        yield {}
        return
    scope = (trace, run_id, attempt, node, [])
    token = _TRACE_NODE.set(scope)
    try:
        with traced_work("node", input=input) as output:
            try:
                yield output
            finally:
                if node in {"order", "shipment"} and input:
                    observed = {check["tool"]: check for check in scope[4]}
                    output["checks"] = [
                        observed.get(
                            tool, {"tool": tool, "result": "unknown", "reason_code": "not_checked"}
                        )
                        for tool in input.get("assigned_checks", ())
                    ]
                    output["evidence_summary"] = {"reads_completed": len(scope[4])}
    finally:
        _TRACE_NODE.reset(token)


@contextmanager
def traced_work(event, **fields):
    scope = _TRACE_NODE.get()
    if scope is None:
        yield None
        return
    trace, run_id, attempt, node, checks = scope
    output = {}
    span_id = uuid4().hex
    start = time.monotonic()
    trace.emit(run_id, event, attempt=attempt, node=node, span_id=span_id, phase="start", **fields)
    try:
        yield output
    except BaseException:
        output.update(status="failed", reason_code="worker_error")
        raise
    finally:
        if event == "tool":
            checks.append({"tool": fields["tool"], **output})
        trace.emit(
            run_id,
            event,
            attempt=attempt,
            node=node,
            span_id=span_id,
            phase="end",
            output=output,
            latency_ms=round((time.monotonic() - start) * 1000),
            **fields,
        )


_DEFAULT = None


def _flush_at_exit(tracer, client):
    """Deliver the last turns when the service stops; both queues are bounded and fail-open."""
    try:
        tracer.flush(3)
        client.flush()
    except Exception:
        pass


def allowed_endpoint(base_url, *, allow_custom=False):
    try:
        endpoint = urlsplit(base_url)
        port = endpoint.port
    except ValueError:
        return False
    if (
        not endpoint.hostname
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.query
        or endpoint.fragment
        or endpoint.path not in ("", "/")
    ):
        return False
    if endpoint.scheme == "http" and endpoint.hostname in {"langfuse-web", "127.0.0.1"}:
        return True
    if endpoint.scheme != "https":
        return False
    return allow_custom or (
        port in (None, 443) and endpoint.hostname in {"cloud.langfuse.com", "us.cloud.langfuse.com"}
    )


_SECRET_FIELD = re.compile(
    r"authorization|cookie|api.?key|password|secret|token|^(env|environment|headers)$", re.I
)
_SENSITIVE_TEXT = re.compile(
    r"(?im)\b(?:authorization|cookie|[\w-]*(?:api.?key|password|secret|token)[\w-]*)"
    r"\s*[:=]\s*[^\n]+"
    r"|\b(?:bearer|basic)\s+[\w./+=-]+"
    r"|\b(?:sk|pk|ghp|github_pat)[-_][\w-]{8,}"
    r"|[\w.+-]+@[\w.-]+\.[a-z]{2,}"
    r"|(?<![\w#])(?:\+?\d[ .()-]*){8,15}(?!\w)"
    r"|\b\d+\s+(?:(?:rue|avenue|boulevard|allée|chemin|place)\s+[^,;\n]+"
    r"|(?:[\w'-]+\s+){1,5}(?:street|st|road|rd|lane|ln|drive|dr|avenue|ave)\b)"
)


def mask_payload(*, data, **kwargs):
    if data is None:
        return None
    if (
        os.environ.get("LANGFUSE_REDACT_FREE_TEXT") == "1"
        or os.environ.get("COMMERCE_PUBLIC_DEMO") == "1"
    ):
        return "[redacted]"
    if isinstance(data, dict):
        return {
            key: value
            if (key == "tool" and isinstance(value, str) and value in TOOLS)
            or (key == "reason_code" and isinstance(value, str) and value in REASONS)
            else "[redacted]"
            if _SECRET_FIELD.search(str(key))
            else mask_payload(data=value)
            for key, value in data.items()
        }
    if isinstance(data, (tuple, list)):
        return [mask_payload(data=value) for value in data]
    if isinstance(data, str):
        for value in sorted(set(os.environ.values()), key=len, reverse=True):
            if len(value) >= 8:
                data = data.replace(value, "[redacted]")
        return _SENSITIVE_TEXT.sub("[redacted]", data)
    return data


def configured_tracer():
    global _DEFAULT
    public = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret = os.environ.get("LANGFUSE_SECRET_KEY")
    base_url = os.environ.get("LANGFUSE_BASE_URL") or os.environ.get("LANGFUSE_HOST", "")
    public_demo = os.environ.get("COMMERCE_PUBLIC_DEMO") == "1"
    local_live = os.environ.get("COMMERCE_STAFF_INVESTIGATION_MODE") == "bedrock"
    if (public_demo or local_live) and base_url.rstrip("/") != "https://cloud.langfuse.com":
        return SafeTracer()
    if not (
        public
        and secret
        and allowed_endpoint(
            base_url, allow_custom=os.environ.get("LANGFUSE_ALLOW_CUSTOM_HOST") == "1"
        )
    ):
        return SafeTracer()
    if _DEFAULT is None:
        try:
            sample_rate = (
                float(os.environ.get("LANGFUSE_SAMPLE_RATE", "0.1")) if public_demo else None
            )
            if local_live:
                sample_rate = 1.0
            elif "LANGFUSE_EVAL_SAMPLE_RATE" in os.environ:
                evaluation_rate = float(os.environ["LANGFUSE_EVAL_SAMPLE_RATE"] or "0.1")
                sample_rate = min(sample_rate, evaluation_rate) if public_demo else evaluation_rate
            from langfuse import Langfuse

            client = Langfuse(
                public_key=public,
                secret_key=secret,
                base_url=base_url,
                timeout=5,
                mask=mask_payload,
                sample_rate=sample_rate,
                flush_interval=1,  # a service stopped by its supervisor loses at most a second
            )
            _DEFAULT = SafeTracer(enabled=True, sink=LangfuseSink(client))
            atexit.register(_flush_at_exit, _DEFAULT, client)
        except Exception:
            _DEFAULT = SafeTracer()
    return _DEFAULT


def observe(engine, run_id, *, tracer=None, event="node", node="worker", attempt=1, reason=None):
    """Read committed progress after a node, outside its business transaction.

    Raw source data stays local. Only explicit enums/counts reach emit(). Even
    local inspection failure cannot alter the business outcome.
    """
    trace = tracer if tracer is not None else configured_tracer()
    if not trace.enabled:
        return

    def enrich():
        try:
            from decisionops.agents import runs as service

            run = service.inspect(engine, run_id)
            root_input = {}
            if event in {"start", "resume"}:
                from decisionops.store import schema as db

                with service.transaction(engine, readonly=True) as connection:
                    order_number = connection.execute(
                        db.orders.select()
                        .with_only_columns(db.orders.c.display_number)
                        .where(db.orders.c.id == run["request"]["order_id"])
                    ).scalar_one_or_none()
                root_input["input"] = {
                    "case_id": run["case_id"],
                    "order_number": order_number,
                    "claim_summary": run["report"],
                }
            if event != "node":
                trace.emit(
                    run_id,
                    event,
                    node=node,
                    status=run["state"],
                    attempt=attempt,
                    reason=reason,
                    case_id=run["case_id"],
                    staff_id=run["contracts"].get("staff_actor"),
                    **root_input,
                )
            counts = {}
            for step in run["steps"]:
                data = step["data"]
                tool = data.get("tool")
                kind = step["kind"]
                if kind in ("read_reserved", "specialist_read_reserved") and tool in TOOLS:
                    counts[tool] = counts.get(tool, 0) + 1
                    if counts[tool] > 1:
                        trace.emit(
                            run_id,
                            "retry",
                            tool=tool,
                            reason="tool_retry",
                            sequence=step["sequence"],
                            attempt=attempt,
                        )
                if "retry" in kind or "interrupted" in kind:
                    trace.emit(
                        run_id,
                        "retry",
                        tool=tool,
                        reason="tool_retry",
                        sequence=step["sequence"],
                        attempt=attempt,
                    )
                if any(word in kind for word in ("fallback", "rejected", "continuation")):
                    trace.emit(
                        run_id,
                        "fallback",
                        reason="fallback",
                        sequence=step["sequence"],
                        attempt=attempt,
                    )
            if run["state"] != "active":
                terminal = run.get("terminal") or {}
                trace.emit(
                    run_id,
                    "stop",
                    node=node,
                    status=run["state"],
                    reason=terminal.get("reason")
                    or ("proposal_ready" if run["state"] == "proposed" else "other"),
                    attempt=attempt,
                    output={
                        "outcome": terminal.get("outcome", run["state"]),
                        "reason_code": terminal.get("reason")
                        or ("proposal_ready" if run["state"] == "proposed" else "other"),
                        "conditions_met": f"{sum(value is True for value in run['assessment']['facts'].values())} of {len(run['assessment']['facts'])}",
                        "proposal_summary": (
                            {"action": "replacement", "items": run["request"]["items"]}
                            if run["state"] == "proposed"
                            else None
                        ),
                    },
                )
        except Exception:
            trace.emit(run_id, "failure", node=node, reason="worker_error", attempt=attempt)

    trace.defer(enrich)


@lru_cache(maxsize=1)
def _priced_models():
    from decisionops.llm.spend import model_catalog

    return frozenset(
        model_catalog(Path(__file__).resolve().parents[2] / "config/model_costs.toml")["models"]
    )


def model_label(model):
    """One name per model: the exact key in config/model_costs.toml, else ollama/<name>."""
    if not isinstance(model, str) or not model.strip():
        return "unspecified"
    name = model.strip().removeprefix("bedrock/")
    if name in _priced_models() or name.startswith("ollama/"):
        return name
    return "ollama/" + name.removeprefix("ollama/")


def model_trace_config(trace_id=None, *, tracer=None, node=None, attempt=1, model=None):
    """Report timing and counters from LangChain, with masked message content.

    With no trace id the call joins the active turn, and with no active turn it is
    not traced at all: a model call is never exported as a root of its own.
    """
    if trace_id is None:
        turn = _TURN.get()
        if turn is None:
            return None
        tracer, trace_id = turn
    trace = tracer if tracer is not None else configured_tracer()
    if not trace.enabled:
        return None
    model = model_label(model)

    from langchain_core.callbacks import BaseCallbackHandler

    class ModelMetrics(BaseCallbackHandler):
        def __init__(self):
            self.started = time.monotonic()
            self.messages = None
            self.span_id = None

        def on_chat_model_start(self, serialized, messages, **kwargs):
            self.messages = [
                {"role": message.type, "content": message.content}
                for group in messages
                for message in group
            ]

            self.started = time.monotonic()
            self.span_id = uuid4().hex
            trace.emit(
                trace_id,
                "model",
                node=node,
                attempt=attempt,
                model=model,
                span_id=self.span_id,
                phase="start",
                input=self.messages,
            )

        def on_llm_end(self, response, **kwargs):
            usage = next(
                (
                    generation.message.usage_metadata
                    for group in response.generations
                    for generation in group
                    if getattr(getattr(generation, "message", None), "usage_metadata", None)
                ),
                {},
            )
            counters = {
                name: usage[name]
                for name in ("input_tokens", "output_tokens", "total_tokens")
                if name in usage
            }
            costs = {}
            if model and (
                os.environ.get("COMMERCE_PUBLIC_DEMO") == "1"
                or os.environ.get("COMMERCE_STAFF_INVESTIGATION_MODE") == "bedrock"
            ):
                from decisionops.llm.public_bedrock import catalog
                from decisionops.llm.spend import charge_nanos

                runtime_id = model.removeprefix("bedrock/")
                if (
                    runtime_id in catalog()["models"]
                    and {"input_tokens", "output_tokens"} <= counters.keys()
                ):
                    costs["cost_nanos"] = charge_nanos(
                        catalog(), runtime_id, counters["input_tokens"], counters["output_tokens"]
                    )
            outputs = []
            for group in response.generations:
                for generation in group:
                    text = getattr(generation, "text", "")
                    try:
                        choice = json.loads(text)
                        prompt = json.loads(self.messages[-1]["content"]) if self.messages else {}
                        index = choice.get("index")
                        actions = prompt.get("allowed_actions", ())
                        if type(index) is int and 0 <= index < len(actions):
                            choice["chosen_action"] = actions[index]
                    except (ValueError, TypeError, AttributeError, KeyError):
                        choice = text
                    outputs.append(choice)
            trace.emit(
                trace_id,
                "model",
                status="success",
                node=node,
                attempt=attempt,
                model=model,
                **({"span_id": self.span_id, "phase": "end"} if self.span_id else {}),
                latency_ms=round((time.monotonic() - self.started) * 1000),
                input=self.messages,
                output=outputs,
                **counters,
                **costs,
            )

        def on_llm_error(self, error, **kwargs):
            trace.emit(
                trace_id,
                "model",
                status="failed",
                output={"status": "failed", "reason_code": "worker_error"},
                node=node,
                attempt=attempt,
                model=model,
                **({"span_id": self.span_id, "phase": "end"} if self.span_id else {}),
                latency_ms=round((time.monotonic() - self.started) * 1000),
            )

    return {"callbacks": [ModelMetrics()]}

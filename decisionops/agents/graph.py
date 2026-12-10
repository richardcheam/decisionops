"""One checkpointed workflow. Durable domain records decide both human gates."""

import os
from typing import TypedDict

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt


class State(TypedDict, total=False):
    binding: dict
    outcome: dict
    phase: str
    job_id: str
    context_version: int
    committed_steps: list
    reservations: list
    session_phases: list
    intake: dict


def build_graph(
    saver=None,
    *,
    entry="specialists",
    collect=None,
    case_for=None,
    confirmed=None,
    execute=None,
    intake=None,
):
    """Compile the topology with process-local I/O scoped to one owned workflow."""

    def review_gate(state):
        binding = state["binding"]
        current = case_for(binding)
        if current and current["status"] == "awaiting_review":
            interrupt({"requires": "approval", **binding})
            current = case_for(binding)
            if current and current["status"] == "awaiting_review":
                raise ValueError("Record a durable review before resuming the graph")
        return {"phase": current["status"] if current else "superseded"}

    def creation_gate(state):
        binding = state["binding"]
        current = case_for(binding)
        if not current or current["status"] not in ("approved", "executed"):
            return {"phase": current["status"] if current else "superseded"}
        if not confirmed(current):
            interrupt({"requires": "creation_confirmation", **binding})
            current = case_for(binding)
            if not current or current["status"] not in ("approved", "executed"):
                return {"phase": current["status"] if current else "superseded"}
            if not confirmed(current):
                raise ValueError("Record a durable creation confirmation before resuming the graph")
        return {"phase": "confirmed"}

    def after_collection(state):
        return "review_gate" if state.get("binding") else END

    def execute_node(_):
        result = execute()
        if result["phase"] == "verified":
            result["phase"] = "executed"
        return result

    builder = StateGraph(State)
    for name in ("intake", "coordinator", "order", "shipment", "join", "legacy"):
        builder.add_node(name, lambda state, node=name: collect(node))
    builder.add_node("review_gate", review_gate)
    builder.add_node("creation_gate", creation_gate)
    builder.add_node("execute", execute_node)
    builder.add_node("notify", lambda _: {"phase": "verified"})
    builder.add_node("customer_intake", lambda state: intake(state["intake"]))
    builder.add_conditional_edges(
        START,
        lambda _: "customer_intake" if entry == "customer" else "intake",
        ["customer_intake", "intake"],
    )
    builder.add_edge("customer_intake", END)
    builder.add_conditional_edges(
        "intake",
        lambda _: "coordinator" if entry == "specialists" else "legacy",
        ["coordinator", "legacy"],
    )
    builder.add_conditional_edges(
        "coordinator", lambda _: [Send("order", {}), Send("shipment", {})], ["order", "shipment"]
    )
    builder.add_edge(["order", "shipment"], "join")
    for node in ("join", "legacy"):
        builder.add_conditional_edges(node, after_collection, ["review_gate", END])
    builder.add_conditional_edges(
        "review_gate",
        lambda state: "creation_gate" if state["phase"] in ("approved", "executed") else END,
        ["creation_gate", END],
    )
    builder.add_conditional_edges(
        "creation_gate",
        lambda state: "execute" if state["phase"] == "confirmed" else END,
        ["execute", END],
    )
    builder.add_conditional_edges(
        "execute", lambda state: "notify" if state["phase"] == "executed" else END, ["notify", END]
    )
    builder.add_edge("notify", END)
    return builder.compile(checkpointer=saver)


def graph_schema(business_schema):
    import hashlib

    if business_schema == "public":
        return "commerce_graph"
    return "commerce_graph_" + hashlib.sha256(business_schema.encode()).hexdigest()[:16]


def checkpoint_url(engine):
    from urllib.parse import quote, urlencode

    with engine.connect() as connection:
        business = connection.exec_driver_sql("SELECT current_schema()").scalar_one()
    namespace = graph_schema(business)
    parsed = engine.url.set(drivername="postgresql").update_query_dict(
        {
            "options": "-csearch_path="
            + namespace
            + " -ctimezone=UTC -cstatement_timeout=5000 -clock_timeout=5000",
            "connect_timeout": "3",
        }
    )
    base = parsed.set(query={}).render_as_string(hide_password=False)
    return namespace, base + "?" + urlencode(dict(parsed.query), quote_via=quote)


def setup_checkpoints(engine):
    import time
    from psycopg import sql
    from decisionops.agents.checkpoints import checkpoint_saver, METADATA_TIMEOUT_SECONDS

    namespace, url = checkpoint_url(engine)
    with checkpoint_saver(url, time.monotonic() + METADATA_TIMEOUT_SECONDS) as saver:
        # App setup may race two newly started workers; serialize schema setup.
        saver.conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (namespace,))
        saver.conn.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(namespace))
        )
        saver.setup()
    return namespace


def proposal_binding(case):
    if not case.get("proposal"):
        return None
    return {
        "case_id": case["id"],
        "proposal_id": case["proposal_id"],
        "generation": case["generation"],
        "content_hash": case["proposal"]["content_hash"],
    }


def bound_case(engine, binding):
    from decisionops.domain.cases import show_case

    with engine.connect() as connection:
        case = show_case(connection, binding["case_id"])
    if proposal_binding(case) != binding:
        return None
    approval = case["approval"]
    if case["status"] in ("approved", "executed") and (
        not approval or approval["content_hash"] != binding["content_hash"]
    ):
        return None
    return case


def complete_job(engine, job_id, token):
    from decisionops.domain import jobs

    with (
        engine.connect().execution_options(isolation_level="READ COMMITTED") as connection,
        connection.begin(),
    ):
        connection.exec_driver_sql("SET LOCAL statement_timeout='5s'")
        outcome = jobs.complete(connection, job_id, token)
    return {"outcome": outcome, "phase": outcome["status"]}


def gate_actions(engine, owned=None):
    """Interruption resumes carry no write authority. Only the worker holds its lease."""
    from decisionops.domain import jobs

    def confirmed(case):
        if not owned:
            return False
        with engine.connect() as connection:
            current = jobs.get_job(connection, owned["id"])
        return (
            current["action"] == "execute"
            and current["case_id"] == case["id"]
            and current["operation_id"] == case["approval"]["operation_id"]
            and current["token"] == owned["token"]
            and current["status"] in ("running", "completed")
        )

    def execute():
        return complete_job(engine, owned["id"], owned["token"])

    return {
        "case_for": lambda binding: bound_case(engine, binding),
        "confirmed": confirmed,
        "execute": execute,
    }


GATES = ("review_gate", "creation_gate")


def thread_graph(thread_id, saver, **kwargs):
    # The checkpoint is shared by the API and independent workers. Hold the lock
    # only for this invocation, and let connection teardown release it on failure.
    saver.conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (thread_id,))
    return build_graph(saver, **kwargs), {"configurable": {"thread_id": thread_id}}


def start_or_continue(workflow, config):
    saved = workflow.get_state(config)
    if not saved.next and (not saved.values or saved.values.get("phase") == "active"):
        return workflow.invoke(
            {"job_id": config["configurable"]["thread_id"]}, config, durability="sync"
        )
    if saved.next and not saved.interrupts:
        return workflow.invoke(None, config, durability="sync")
    return saved.values


def projection(engine, run):
    from decisionops.domain.cases import show_case

    if run["state"] != "proposed":
        return {"phase": run["state"]}
    with engine.connect() as connection:
        case = show_case(connection, run["case_id"])
    if (
        case["generation"] != run["generation"]
        or case["proposal_id"] != run["terminal"]["proposal_id"]
    ):
        return {"phase": "superseded"}
    return {"phase": case["status"], "binding": proposal_binding(case)}


def run(engine, fence, adapters=None, cancel=None, after_node=None, node_delay=0, tracer=None):
    """Collect and join specialist evidence, then checkpoint the same run's human gates."""
    import time
    from datetime import UTC, datetime

    from decisionops.agents import run_jobs as jobs
    from decisionops.agents import runs as service
    from decisionops.agents import specialists as multi
    from decisionops.agents.checkpoints import (
        BoundedSaver,
        METADATA_TIMEOUT_SECONDS,
        checkpoint_saver,
    )
    from decisionops.agents.observability import model_trace_config, observe, traced_node
    from decisionops.domain.cases import clock
    from contextlib import contextmanager

    if not 0 <= node_delay <= 0.5:
        raise ValueError("Node delay bounded to 0..0.5s")
    adapters = adapters or {}
    initial = multi.current(engine, fence)
    model_name = initial["contracts"].get("specialist_model")
    if model_name:
        if adapters:
            raise ValueError("A local model investigation uses its saved model")
        from decisionops.agents.contracts import MockSpecialist, ModelDirectedSpecialist
        from decisionops.llm.model import ChatModel

        from decisionops.llm.public_bedrock import (
            PublicBedrockModel,
            local_bedrock,
            metered_bedrock,
            public_demo,
        )

        public = public_demo()
        metered = public or local_bedrock()
        model = (
            (PublicBedrockModel() if metered_bedrock() else None)
            if metered
            else ChatModel.from_environment(model=model_name)
        )
        if metered and model is not None and model.model != model_name:
            model = None

        def choose(request, **limits):
            from decisionops.llm.public_bedrock import attributed

            binding = request["binding"]
            with attributed(binding["run_id"], binding["call_id"]):
                return _choose(request, **limits)

        def _choose(request, **limits):
            config = model_trace_config(
                initial["id"],
                tracer=tracer,
                node=request["features"]["specialist"],
                attempt=attempt,
                model=model_name if metered else f"ollama/{model_name}",
            )
            return model.specialist(request, config=config, **limits)

        adapter = ModelDirectedSpecialist(choose, enabled=True) if model else MockSpecialist()
        if metered and model:

            class PublicSpecialist:
                decision_source = "model_directed_specialist"

                def choose(self, request, cancel):
                    try:
                        return adapter.choose(request, cancel)
                    except (ValueError, TimeoutError):
                        observe(
                            engine,
                            initial["id"],
                            tracer=tracer,
                            event="fallback",
                            attempt=attempt,
                            reason="public_model_unavailable",
                        )
                        return MockSpecialist().choose(request, cancel)

            public_adapter = PublicSpecialist()
            adapters = {"order": public_adapter, "shipment": public_adapter}
        else:
            adapters = {"order": adapter, "shipment": adapter}

    with service.transaction(engine, readonly=True) as connection:
        job = jobs.get(connection, fence.job_id)
        if job["action"] != jobs.SPECIALIST_ACTION:
            raise ValueError("Wrong graph job partition")
        if initial["state"] == "active":
            fence.check(connection, initial, False)
    attempt = job["claims"]
    observe(
        engine,
        initial["id"],
        tracer=tracer,
        event="resume" if attempt > 1 else "start",
        attempt=attempt,
    )
    if multi.stopped(cancel):
        return initial
    if initial["state"] == "active" and attempt > 1:
        multi.recover(engine, fence)
    setup_checkpoints(engine)
    _, url = checkpoint_url(engine)
    end = time.monotonic() + (
        max(0, (min(initial["deadline"], job["lease_until"]) - datetime.now(UTC)).total_seconds())
        if initial["state"] == "active"
        else METADATA_TIMEOUT_SECONDS
    )

    actions = {
        "intake": lambda: multi.support(engine, fence, tools=("order_manifest",), cancel=cancel),
        "coordinator": lambda: multi.support(
            engine, fence, tools=("replacement_policy",), cancel=cancel
        ),
        "order": lambda: multi.branch(
            engine, fence, "order", adapter=adapters.get("order"), cancel=cancel
        ),
        "shipment": lambda: multi.branch(
            engine, fence, "shipment", adapter=adapters.get("shipment"), cancel=cancel
        ),
        "join": lambda: multi.join(engine, fence, cancel=cancel),
    }

    def collect(name):
        if cancel is not None:
            cancel.wait(node_delay)
        elif node_delay:
            time.sleep(node_delay)
        current = multi.current(engine, fence)
        if current["state"] == "active" and not multi.stopped(cancel):
            jobs.renew(engine, fence.job_id, fence.token)
            from decisionops.agents.registry import LOST_SHIPMENT

            with traced_node(
                tracer,
                initial["id"],
                attempt,
                name,
                input={
                    "case_id": initial["case_id"],
                    "request": initial["request"],
                    "state": current["state"],
                    "assigned_checks": dict(LOST_SHIPMENT.branches).get(name, ()),
                },
            ) as output:
                actions[name]()
                current = multi.current(engine, fence)
                output.update(
                    state=current["state"],
                    stop_reason=(current.get("terminal") or {}).get("reason"),
                )
        observe(engine, initial["id"], tracer=tracer, node=name, attempt=attempt)
        if after_node is not None:
            after_node(name, current)
        return projection(engine, current) if name == "join" else {}

    class LiveSaver(BoundedSaver):
        @contextmanager
        def _cursor(self, *, pipeline=False):
            with service.transaction(engine, readonly=True) as connection:
                current = service.row(connection, initial["id"])
                if current["state"] == "active":
                    owned = fence.check(connection, current, False)
                    remaining = (
                        min(current["deadline"], owned["lease_until"]) - clock(connection)
                    ).total_seconds()
                else:
                    remaining = METADATA_TIMEOUT_SECONDS
                self.end = time.monotonic() + max(0, remaining)
            with super()._cursor(pipeline=pipeline) as cursor:
                yield cursor

    with checkpoint_saver(url, end) as bounded:
        try:
            workflow, config = thread_graph(
                initial["id"], LiveSaver(bounded.conn, end), collect=collect, **gate_actions(engine)
            )
            start_or_continue(workflow, config)
        except Exception:
            observe(
                engine,
                initial["id"],
                tracer=tracer,
                event="failure",
                reason="worker_error",
                attempt=attempt,
            )
            raise
    return multi.current(engine, fence)


def run_decisions(engine, owned, drive):
    """Run the simulated legacy adapter in the same graph and at the same gates."""
    import time

    from decisionops.agents import runs as service
    from decisionops.agents.checkpoints import METADATA_TIMEOUT_SECONDS, checkpoint_saver

    setup_checkpoints(engine)
    _, url = checkpoint_url(engine)
    result = {}

    def collect(name):
        if name != "legacy":
            return {}
        result.update(drive())
        return projection(engine, service.inspect(engine, owned["run_id"]))

    with checkpoint_saver(url, time.monotonic() + METADATA_TIMEOUT_SECONDS + 30) as saver:
        workflow, config = thread_graph(
            owned["run_id"], saver, entry="legacy", collect=collect, **gate_actions(engine)
        )
        start_or_continue(workflow, config)
    return result or {
        "event": "terminal",
        "state": service.inspect(engine, owned["run_id"])["state"],
    }


def lookup_thread(connection, binding):
    import sqlalchemy as sa
    from decisionops.store import schema as db

    run = connection.execute(
        sa.select(db.adaptive_runs.c.id).where(
            db.adaptive_runs.c.case_id == binding["case_id"],
            db.adaptive_runs.c.generation == binding["generation"],
            db.adaptive_runs.c.state == "proposed",
            db.adaptive_runs.c.terminal["proposal_id"].as_string() == binding["proposal_id"],
        )
    ).scalar_one_or_none()
    if run:
        return run
    return connection.execute(
        sa.select(db.jobs.c.id).where(
            db.jobs.c.case_id == binding["case_id"],
            db.jobs.c.status == "completed",
            db.jobs.c.action == "investigate",
            db.jobs.c.outcome["proposal_id"].as_string() == binding["proposal_id"],
        )
    ).scalar_one_or_none()


def resume_review(engine, case):
    """Advance the interrupted thread after an authenticated review commits."""
    import time

    from decisionops.agents.checkpoints import METADATA_TIMEOUT_SECONDS, checkpoint_saver
    from langgraph.types import Command

    binding = proposal_binding(case)
    if not binding:
        return
    with engine.connect() as connection:
        thread_id = lookup_thread(connection, binding)
    if thread_id is None:
        return
    _, url = checkpoint_url(engine)
    with checkpoint_saver(url, time.monotonic() + METADATA_TIMEOUT_SECONDS) as saver:
        workflow, config = thread_graph(
            thread_id,
            saver,
            entry="legacy",
            collect=lambda name: {"binding": binding, "phase": case["status"]}
            if name == "legacy"
            else {},
            **gate_actions(engine),
        )
        saved = workflow.get_state(config)
        if saved.values.get("binding") != binding:
            workflow.invoke({"job_id": thread_id}, config, durability="sync")
        elif saved.next == ("review_gate",):
            signal = Command(resume=True) if saved.interrupts else None
            workflow.invoke(signal, config, durability="sync")


def run_graph(engine, job_id, token):
    """Project a rules investigation or complete an explicitly confirmed execution job."""
    import time

    from decisionops.agents.checkpoints import METADATA_TIMEOUT_SECONDS, checkpoint_saver
    from decisionops.domain import jobs
    from decisionops.domain.cases import show_case
    from langgraph.types import Command

    with engine.connect() as connection:
        owned = jobs.get_job(connection, job_id)
        if owned["token"] != token:
            raise jobs.LeaseLost("Job lease belongs to another worker")
        is_execution = owned["action"] == "execute"
        case = show_case(connection, owned["case_id"]) if is_execution else None
        binding = (
            proposal_binding(case)
            if case
            and case["approval"]
            and case["approval"]["operation_id"] == owned["operation_id"]
            else None
        )
        if is_execution and binding is None:
            raise ValueError("Execution job no longer matches an exact approval")
        thread_id = lookup_thread(connection, binding) if binding else None

    def collect(name):
        if name != "legacy":
            return {}
        if is_execution:
            return {"phase": case["status"], "binding": binding}
        result = complete_job(engine, job_id, token)
        if result["phase"] == "awaiting_review":
            result["binding"] = proposal_binding(result["outcome"])
        return result

    _, url = checkpoint_url(engine)
    with checkpoint_saver(url, time.monotonic() + METADATA_TIMEOUT_SECONDS) as saver:
        workflow, config = thread_graph(
            thread_id or job_id,
            saver,
            entry="legacy",
            collect=collect,
            **gate_actions(engine, owned if is_execution else None),
        )
        saved = workflow.get_state(config)
        if not is_execution:
            result = start_or_continue(workflow, config)
        elif saved.values.get("binding") != binding:
            # Old checkpoints, or one lost before the proposal commit, may not
            # contain a binding. Only the exact stored approval can rebuild it.
            result = workflow.invoke({"job_id": job_id}, config, durability="sync")
        elif saved.next and saved.next[0] in GATES and saved.interrupts:
            result = workflow.invoke(Command(resume=True), config, durability="sync")
        elif saved.next:
            result = workflow.invoke(None, config, durability="sync")
        elif owned["status"] == "completed":
            result = saved.values
        else:
            result = workflow.invoke({"job_id": job_id}, config, durability="sync")
    return {"job_id": job_id, "phase": result["phase"], "outcome": result.get("outcome")}


def inspect_graph(engine, job_id):
    import time
    import sqlalchemy as sa

    from decisionops.agents.checkpoints import METADATA_TIMEOUT_SECONDS, checkpoint_saver
    from decisionops.store import schema as db

    with engine.connect() as connection:
        # Execution jobs now share their originating investigation checkpoint.
        review = (
            connection.execute(
                sa.select(db.reviews.c.case_id, db.reviews.c.generation, db.reviews.c.proposal_id)
                .join(db.jobs, db.jobs.c.operation_id == db.reviews.c.operation_id)
                .where(db.jobs.c.id == job_id, db.jobs.c.action == "execute")
            )
            .mappings()
            .one_or_none()
        )
        thread_id = lookup_thread(connection, review) if review else None
    _, url = checkpoint_url(engine)
    with checkpoint_saver(url, time.monotonic() + METADATA_TIMEOUT_SECONDS) as saver:
        workflow = build_graph(saver)
        state = workflow.get_state({"configurable": {"thread_id": thread_id or job_id}})
        return {
            "job_id": job_id,
            "values": dict(state.values),
            "next": list(state.next),
            "interrupts": [item.value for item in state.interrupts],
        }


def resume_graph(engine, job_id):
    from decisionops.domain import jobs
    from decisionops.domain.cases import show_case

    with engine.connect() as connection:
        job = jobs.get_job(connection, job_id)
        case = show_case(connection, job["case_id"])
    if case["status"] in ("open", "awaiting_review"):
        raise ValueError("Record a durable review before resuming the graph")
    resume_review(engine, case)
    state = inspect_graph(engine, job_id)["values"]
    if not state:
        raise ValueError("No checkpoint found; replay completed job first")
    return {"job_id": job_id, "phase": state["phase"], "outcome": state.get("outcome")}

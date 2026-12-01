"""One graph fans out bounded reads and waits on separate durable decisions."""

from threading import Barrier

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
import pytest


def test_parallel_specialists_and_independent_durable_interrupts():
    from decisionops.agents.graph import build_graph

    binding = {
        "case_id": "case",
        "generation": 2,
        "proposal_id": "proposal",
        "content_hash": "hash",
    }
    case = {"status": "awaiting_review"}
    effects = []
    observed = set()
    fan_out = Barrier(2, timeout=5)

    def node(name):
        observed.add(name)
        if name in ("order", "shipment"):
            fan_out.wait()
        if name == "join":
            assert {"order", "shipment"} <= observed
            return {"binding": binding, "phase": "awaiting_review"}
        return {}

    def execute():
        effects.append("created")
        return {"phase": "verified"}

    saver = InMemorySaver()
    config = {"configurable": {"thread_id": "case-thread"}}
    workflow = build_graph(
        saver,
        entry="specialists",
        collect=node,
        case_for=lambda _: case,
        confirmed=lambda _: case.get("confirmed") is True,
        execute=execute,
    )
    workflow.invoke({}, config)
    assert workflow.get_state(config).next == ("review_gate",)
    with pytest.raises(ValueError, match="durable review"):
        workflow.invoke(Command(resume={"decision": "approve"}), config)
    assert effects == []
    case["status"] = "approved"
    workflow.invoke(Command(resume=True), config)
    assert workflow.get_state(config).next == ("creation_gate",)
    with pytest.raises(ValueError, match="durable creation confirmation"):
        workflow.invoke(Command(resume={"confirmed": True}), config)
    assert effects == []
    case["confirmed"] = True
    assert workflow.invoke(Command(resume=True), config)["phase"] == "verified"
    assert effects == ["created"]


def test_postgres_api_resumes_same_specialist_thread_after_each_human_action():
    import os
    import unittest

    if not os.environ.get("COMMERCE_TEST_DATABASE_URL"):
        pytest.skip("Requires isolated PostgreSQL")

    import test_commerce_staff_investigation as fixtures
    from decisionops.agents import execution_worker, investigation_worker
    from decisionops.agents.graph import inspect_graph

    class Fixture(unittest.TestCase):
        setUp = fixtures.StaffInvestigationTests.setUp
        cleanup = fixtures.StaffInvestigationTests.cleanup
        case = fixtures.StaffInvestigationTests.case
        client = fixtures.StaffInvestigationTests.client
        start = fixtures.StaffInvestigationTests.start

    fixture = Fixture()
    try:
        fixture.setUp()
        case = fixture.case()
        path = "/api/cases/" + case["id"]
        client = fixture.client("mock-specialists")
        admitted = fixture.start(client, case)
        assert admitted.status_code == 202
        thread_id = admitted.json()["run_id"]
        saved = investigation_worker.work_once(fixture.engine)
        assert saved == {"event": "specialists", "state": "proposed", "run_id": thread_id}

        approval = inspect_graph(fixture.engine, thread_id)
        assert approval["next"] == ["review_gate"]
        assert approval["interrupts"][0]["requires"] == "approval"
        assert "token" not in approval["values"]
        detail = client.get(path).json()
        payload = {
            "generation": detail["generation"],
            "proposal_id": detail["proposal_id"],
            "content_hash": detail["proposal"]["content_hash"],
            "decision": "approve",
        }
        assert (
            client.post(path + "/review", json={**payload, "content_hash": "0" * 64}).status_code
            == 409
        )
        assert inspect_graph(fixture.engine, thread_id)["next"] == ["review_gate"]
        accepted = client.post(path + "/review", json=payload)
        assert accepted.status_code == 200
        assert inspect_graph(fixture.engine, thread_id)["next"] == ["creation_gate"]
        assert execution_worker.work_once(fixture.engine) == {"event": "idle"}
        assert client.get(path).json()["operation"] is None

        operation = accepted.json()["approval"]["operation_id"]
        confirmation = client.post(path + "/execute", json={"operation_id": operation})
        assert confirmation.status_code == 202
        assert execution_worker.work_once(fixture.engine)["phase"] == "verified"
        result = inspect_graph(fixture.engine, thread_id)
        assert result["next"] == []
        assert result["values"]["phase"] == "verified"
        assert (
            inspect_graph(fixture.engine, confirmation.json()["id"])["values"] == result["values"]
        )
        assert client.get(path).json()["operation"]["operation_id"] == operation
    finally:
        fixture.doCleanups()

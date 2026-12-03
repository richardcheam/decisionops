"""Role-scoped overrides and delivery insights against real PostgreSQL."""

from tests.test_commerce_batches import batch_app, ids_for  # noqa: F401


def test_overrides_require_reason_and_save_exact_choices(batch_app):  # noqa: F811
    from decisionops.domain.cases import investigate_case

    engine, api, other = batch_app
    manager = ("batch-manager", "fictional-manager-only")
    case, second = ids_for(engine)[:2]
    with engine.begin() as c:
        initial = investigate_case(c, case)
        investigate_case(c, second)
    path = "/api/cases/" + case
    change = {"generation": initial["generation"], "action": "refund"}
    assert api.post(path + "/resolution-proposal", auth=manager, json=change).status_code == 409
    updated = api.post(
        path + "/resolution-proposal",
        auth=manager,
        json={
            **change,
            "override_code": "customer_context",
            "override_note": "Customer declined replacement",
        },
    )
    assert updated.status_code == 200, updated.text
    latest = updated.json()
    proposal = latest["proposal"]
    reject = {
        "decision": "reject",
        "generation": latest["generation"],
        "proposal_id": proposal["id"],
        "content_hash": proposal["content_hash"],
    }
    assert api.post(path + "/review", auth=manager, json=reject).status_code == 409
    assert (
        api.post(
            path + "/review",
            auth=manager,
            json={
                **reject,
                "override_code": "other",
            },
        ).status_code
        == 409
    )
    rejected = api.post(
        path + "/review",
        auth=manager,
        json={
            **reject,
            "override_code": "policy_too_lenient",
            "reason": "Refund needs review",
        },
    )
    assert rejected.status_code == 200, rejected.text

    escalation = "/api/cases/" + second + "/escalate"
    assert (
        api.post(escalation, auth=manager, json={"reason": "Disputed evidence"}).status_code == 409
    )
    response = api.post(
        escalation,
        auth=manager,
        json={
            "override_code": "wrong_evidence",
            "reason": "Disputed evidence",
        },
    )
    assert response.status_code == 200, response.text
    overrides = api.get("/api/approval-policy", auth=manager).json()["shadow"]["overrides"]
    assert [row["details"]["decision"] for row in overrides] == ["escalate", "reject", "refund"]
    assert overrides[1]["details"]["content_hash"] == proposal["content_hash"]
    assert overrides[2]["details"]["content_hash"] == initial["proposal"]["content_hash"]
    assert overrides[2]["details"]["value_minor"] == 2900
    assert other.get("/api/approval-policy", auth=manager).json()["shadow"]["overrides"] == []


def test_staff_insights_aggregate_owned_parcels_without_writes(batch_app):  # noqa: F811
    from decisionops.agents.grounding import is_grounded

    _, api, other = batch_app
    manager = ("batch-manager", "fictional-manager-only")
    path = "/api/operations/insights"
    assert api.get(path).status_code == 401
    result = api.get(path, auth=manager)
    assert result.status_code == 200, result.text
    facts = result.json()
    assert sum(row["parcels"] for row in facts["groups"]) > 0
    assert sum(row["lost"] for row in facts["groups"]) >= 4
    assert is_grounded(facts["summary"]["text"], facts)
    assert not other.get(path, auth=manager).json()["groups"]

    chat = (
        "/api/conversations/" + api.post("/api/conversations", auth=manager, json={}).json()["id"]
    )
    response = api.post(
        chat + "/messages",
        auth=manager,
        json={"message": "Why so many lost parcels this week?", "request_id": "read-insights"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["intent"] == "delivery_insights"
    assert "records do not establish a cause" in response.json()["text"]

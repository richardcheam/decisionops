"""The workspace queue: one status chip per case, from records only, read-only, staff and managers only."""

from test_copilot import MANAGER, copilot_app  # noqa: F401


def test_the_queue_lists_open_cases_with_one_chip_each_and_no_write(copilot_app):  # noqa: F811
    _engine, api = copilot_app
    response = api.get("/api/copilot/queue", headers=MANAGER)
    assert response.status_code == 200
    body = response.json()
    assert body["open"] == len([c for c in body["cases"] if c["chip"] != "Resolved"])
    assert body["cases"]
    chips = {"Needs you", "Investigating", "Proposal ready", "Waiting", "Resolved"}
    for case in body["cases"]:
        assert case["chip"] in chips
        assert case["order"].startswith("FR-")
        assert case["kind"] and case["note"] and case["city"]
    assert {g["label"] for g in body["groups"]} == {c["kind"] for c in body["cases"]}
    assert api.post("/api/copilot/queue", headers=MANAGER).status_code in (404, 405)


def test_the_queue_needs_a_sign_in(copilot_app):  # noqa: F811
    _engine, api = copilot_app
    assert api.get("/api/copilot/queue").status_code in (401, 403)


def test_a_late_case_with_nothing_reported_waits_and_a_running_investigation_shows(copilot_app):  # noqa: F811
    from decisionops.chat.cards import _chip

    assert _chip("Late", "open", False, True) == "Waiting"
    assert _chip("Late", "open", True, True) == "Investigating"
    assert _chip("Lost", "awaiting_review", False, False) == "Proposal ready"
    assert _chip("Lost", "executed", False, False) == "Resolved"
    assert _chip("Evidence conflict", "needs_review", False, False) == "Needs you"


def test_a_resolved_case_appears_and_counts_as_not_open(copilot_app):  # noqa: F811
    engine, api = copilot_app
    import sqlalchemy as sa

    from decisionops.store import schema as db

    with engine.begin() as c:
        case = (
            c.execute(
                sa.select(db.delivery_case_links.c.case_id).where(
                    db.delivery_case_links.c.active.is_(True)
                )
            )
            .scalars()
            .first()
        )
        c.execute(db.cases.update().where(db.cases.c.id == case).values(status="executed"))
    body = api.get("/api/copilot/queue", headers=MANAGER).json()
    row = next(r for r in body["cases"] if r["case_id"] == case)
    assert row["chip"] == "Resolved"
    assert body["open"] == len([c for c in body["cases"] if c["chip"] != "Resolved"])


def test_no_row_carries_text_a_customer_wrote(copilot_app):  # noqa: F811
    _engine, api = copilot_app
    body = api.get("/api/copilot/queue", headers=MANAGER).json()
    assert all(set(case) >= {"order", "customer", "kind", "chip", "note"} for case in body["cases"])
    assert not any("message" in case for case in body["cases"])


def test_a_case_view_carries_its_drafts_read_only(copilot_app):  # noqa: F811
    _engine, api = copilot_app
    queue = api.get("/api/copilot/queue", headers=MANAGER).json()["cases"]
    view = api.get(f"/api/copilot/cases/{queue[0]['case_id']}", headers=MANAGER).json()
    assert set(view) == {"activity", "cards", "drafts"}
    assert all(
        d["type"] == "draft" and d["kind"] in ("customer_reply", "carrier_claim")
        for d in view["drafts"]
    )
    assert all(
        d.get("source") in (None, "fixed template") or d["kind"] == "carrier_claim"
        for d in view["drafts"]
    )

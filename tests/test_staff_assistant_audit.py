from evals.copilot.staff_assistant_audit import audit_rows, observations, rescored


def test_audit_covers_every_saved_nova_miss():
    rows = audit_rows()
    assert len(rows) == 21
    assert sum(row["verdict"] == "false_negative" for row in rows) == 2


def test_wording_equivalents_keep_exact_amounts_and_verified_timestamps():
    questions, rows = observations()
    for key, wrong in (
        ("staff-assistant-0-0", "800 parcels arrived this week."),
        ("staff-assistant-3-2", "The loss update was on 28 Nov 2024, 12:00."),
    ):
        observed = next(row for row in rows if row["id"] == key)
        assert rescored(questions[key], observed)
        assert not rescored(questions[key], {**observed, "answer": {"text": wrong}})
        assert not rescored(questions[key], {**observed, "tools": []})

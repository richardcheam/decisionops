import pytest

from decisionops.agents.grounding import is_grounded


FACTS = {
    "count": 4,
    "rate": "25.0%",
    "week_start": "2026-11-23",
    "example": "#FR-10482",
    "offset": "12:04",
}


@pytest.mark.parametrize(
    "text",
    [
        "4 parcels (#FR-10482 is an example).",
        "The rate was 25,0 % on 23 Nov 2026.",
        "Le 23 novembre à 12:04.",
        "23/11/2026",
    ],
)
def test_grounding_accepts_equivalent_formats_from_facts(text):
    assert is_grounded(text, FACTS)


@pytest.mark.parametrize(
    "text",
    [
        "5 parcels.",
        "Five parcels.",
        "Yesterday.",
        "The rate was 4%.",
        "Year 2026.",
        "24 Nov.",
        "23 Nov 2025.",
        "#FR-10483",
        "25 parcels.",
        "12:05",
        "2026-02-31",
        "",
    ],
)
def test_grounding_rejects_novel_entities(text):
    assert not is_grounded(text, FACTS)


def test_summary_falls_back_when_the_model_invents_a_count():
    from decisionops.agents.weekly_summary import summarize

    facts = {"week": "2026-11-23", "current_week": {"parcels": 20, "lost": 4, "damaged": 1}}
    response = summarize(facts, lambda *_: {"text": "17 parcels were lost."})
    assert response["source"] == "aggregates"
    assert "4 of 20" in response["text"]


def test_baseline_does_not_flag_tiny_or_flat_cohorts():
    from decisionops.store.delivery_insights import elevated

    assert not elevated(3, 5, 1, 10)
    assert not elevated(10, 100, 40, 400)
    assert elevated(45, 100, 25, 400)

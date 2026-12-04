"""Policy citations are scoped to a recorded policy check and its documented version."""

import os

import pytest
import sqlalchemy as sa


@pytest.fixture
def policy():
    return {
        "id": "demo-fr-policy-v1",
        "store_id": "demo-store",
        "version": 100,
        "allow_confirmed_loss": True,
        "max_units": 10,
        "carrier_max_age_seconds": 86400,
    }


@pytest.mark.parametrize(
    ("quantity", "allowed", "section"), [(10, True, "3.1"), (11, False, "3.2")]
)
def test_citation_explains_the_observed_policy_check(policy, quantity, allowed, section):
    from decisionops.store.policy_citations import cite_policy_check, get_clause

    check = cite_policy_check(None, [policy], {"requested": quantity}, allowed, "2026-01-01")
    clause = check["citation"]
    assert clause["section"] == section
    assert clause["text"] == get_clause(clause["document"], section).text
    assert clause["href"] == f"/api/policies/{clause['document']}/{section}"
    assert check["observed_at"] == "2026-01-01"


@pytest.mark.parametrize(
    ("changed", "allowed"),
    [
        ({"version": 101}, True),
        ({"store_id": "other-store"}, True),
        ({"max_units": 11}, True),
        ({}, None),
        ({}, False),
    ],
)
def test_missing_changed_or_inconsistent_policy_is_not_cited(policy, changed, allowed):
    from decisionops.store.policy_citations import cite_policy_check

    assert cite_policy_check(None, [policy | changed], {"requested": 10}, allowed, "") is None
    assert cite_policy_check(None, [], {"requested": 10}, allowed, "") is None


def test_retrieval_handles_an_empty_query_and_returns_distinct_source_clauses():
    from decisionops.store.policy_citations import search

    matches, method = search("when is my signed proof of delivery relevant?", limit=3)
    assert method == "lexical"
    assert matches[0].document == "carrier-terms-v1"
    assert len({(clause.document, clause.section) for clause in matches}) == len(matches)
    assert search("...")[0] == []


@pytest.mark.skipif(not os.environ.get("COMMERCE_TEST_DATABASE_URL"), reason="requires PostgreSQL")
def test_pgvector_ranking_or_safe_fallback(monkeypatch):
    from decisionops.store import policy_citations

    url = os.environ["COMMERCE_TEST_DATABASE_URL"]
    engine = sa.create_engine(url)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            extension = connection.exec_driver_sql(
                "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
            ).scalar_one()
            matches, method = policy_citations.search(
                "replacement quantity limit", connection, limit=1
            )
            assert method == ("pgvector" if extension else "lexical")
            assert matches[0].section == "3.2"

            def unavailable(active, *_):
                active.exec_driver_sql("SELECT missing_policy_vector_function()")

            monkeypatch.setattr(policy_citations, "vector_search", unavailable)
            fallback, method = policy_citations.search(
                "replacement quantity limit", connection, limit=1
            )
            assert method == "lexical"
            assert fallback == matches
            assert connection.exec_driver_sql("SELECT 1").scalar_one() == 1
    finally:
        engine.dispose()

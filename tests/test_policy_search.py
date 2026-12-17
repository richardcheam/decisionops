"""Policy retrieval relevance controls and version boundaries."""

from dataclasses import replace
from datetime import date
import os
from pathlib import Path
import uuid

import pytest


class FakeEmbedder:
    model_id = "test-embedder"

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, query):
        return (
            [1.0, 0.0, *([0.0] * 1022)]
            if "parcel" in query.casefold()
            else [0.0, 1.0, *([0.0] * 1022)]
        )


@pytest.fixture(scope="module")
def policy_db():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL with pgvector")
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url

    from decisionops.store.database import database_engine

    schema = "policy_search_" + uuid.uuid4().hex
    admin = database_engine(url)
    engine = database_engine(
        make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    )
    try:
        with admin.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
        admin.dispose()


@pytest.fixture
def indexed(policy_db):
    from decisionops.store.policy_search import PolicyClause, index_policy_clauses

    clause = PolicyClause(
        clause_id="fr-old",
        document="delivery",
        document_title="Transport",
        section="1.2",
        title="Dommage",
        text="Signalez les colis endommagés.",
        store_id="one",
        language="fr",
        version=100,
        effective_from=date(2025, 1, 1),
        parent_section="1",
        parent_text="Procédure générale",
    )
    current = replace(clause, clause_id="fr-current", version=101, effective_from=date(2026, 1, 1))
    with policy_db.connect() as connection:
        transaction = connection.begin()
        try:
            index_policy_clauses(
                connection,
                [
                    clause,
                    current,
                    replace(current, clause_id="wrong-store", store_id="two"),
                    replace(
                        current, clause_id="wrong-language", language="en", text="Damaged parcel"
                    ),
                    replace(
                        current,
                        clause_id="draft",
                        version=200,
                        effective_from=date(2026, 1, 2),
                        authoritative=False,
                    ),
                    replace(
                        current,
                        clause_id="fr-next",
                        version=102,
                        effective_from=date(2027, 1, 1),
                        language="en",
                    ),
                ],
                embedder=FakeEmbedder(),
            )
            yield connection, current
        finally:
            transaction.rollback()


@pytest.mark.parametrize("mode", ["lexical", "dense", "hybrid"])
def test_filters_exclude_other_tenants_languages_and_policy_versions(indexed, mode):
    from decisionops.store.policy_search import SearchOptions, search_policy

    connection, _ = indexed
    matches = search_policy(
        connection,
        "endommagé",
        store_id="one",
        language="fr",
        as_of=date(2026, 8, 1),
        options=SearchOptions(mode=mode, headers=True, parent=True),
        embedder=FakeEmbedder(),
    )
    assert [(match.clause_id, match.parent_text) for match in matches] == [
        ("fr-current", "Procédure générale")
    ]


def test_a_case_version_must_match_the_active_version(indexed):
    from decisionops.store.policy_search import search_policy

    connection, _ = indexed
    filters = dict(store_id="one", language="fr")
    args = connection, "endommagé"
    old = search_policy(*args, as_of=date(2025, 12, 31), policy_version=100, **filters)
    assert [match.clause_id for match in old] == ["fr-old"]
    assert search_policy(*args, as_of=date(2026, 1, 1), policy_version=100, **filters) == []
    assert search_policy(*args, as_of=date(2027, 1, 1), **filters) == []


def test_dense_relevance_threshold_rejects_unrelated_neighbors(indexed):
    from decisionops.store.policy_search import SearchOptions, search_policy

    connection, _ = indexed
    assert (
        search_policy(
            connection,
            "parcel",
            store_id="one",
            language="fr",
            as_of=date(2026, 8, 1),
            options=SearchOptions(mode="dense", min_dense_similarity=0.1),
            embedder=FakeEmbedder(),
        )
        == []
    )


def test_stable_citations_reject_changed_text_and_cross_store_reads(indexed):
    from decisionops.store.policy_search import get_policy_clause, index_policy_clauses

    connection, current = indexed
    with pytest.raises(ValueError, match="immutable"):
        index_policy_clauses(connection, [replace(current, text="Different policy.")])
    found = get_policy_clause(connection, current.clause_id, store_id="one")
    assert found is not None
    assert found.text == current.text
    assert get_policy_clause(connection, current.clause_id, store_id="two") is None


def test_reciprocal_rank_fusion_rewards_agreement():
    from decisionops.store.policy_search import reciprocal_rank_fusion

    assert reciprocal_rank_fusion(
        ["dense-first", "both", "dense-last"], ["lexical-first", "both"]
    ) == ["both", "dense-first", "lexical-first", "dense-last"]


def test_product_model_endpoints_reject_cloud_ollama():
    from decisionops.llm.policy_models import OllamaEmbedder

    with pytest.raises(ValueError, match="local"):
        OllamaEmbedder("https://example.org", "qwen3-embedding:0.6b")
    with pytest.raises(ValueError, match="local"):
        OllamaEmbedder("http://localhost:11434", "embedding-model:cloud")


def test_rerank_rejects_low_scores_and_preserves_a_separate_parent_context(indexed):
    from decisionops.store.policy_search import SearchOptions, index_policy_clauses, search_policy

    class Reranker:
        def score(self, query, passages):
            return [3.0 if "Source fiable" in passage else -2.0 for passage in passages]

    connection, current = indexed
    preferred = replace(current, clause_id="preferred", title="Source fiable")
    index_policy_clauses(connection, [preferred])
    matches = search_policy(
        connection,
        "endommagé",
        store_id="one",
        language="fr",
        as_of=date(2026, 8, 1),
        options=SearchOptions(rerank=True, parent=True, min_rerank_score=0),
        reranker=Reranker(),
    )
    assert [(clause.clause_id, clause.text, clause.parent_text) for clause in matches] == [
        ("preferred", "Signalez les colis endommagés.", "Procédure générale")
    ]


def test_auto_uses_the_frozen_dense_profile_for_a_matching_local_index(indexed, monkeypatch):
    from decisionops.llm.policy_models import PolicyModelSettings
    from decisionops.store.policy_search import configured_search_policy

    monkeypatch.setenv("COMMERCE_POLICY_SEARCH_MODE", "auto")
    monkeypatch.setenv("COMMERCE_POLICY_EMBEDDING_PROVIDER", "ollama")
    monkeypatch.setattr(PolicyModelSettings, "embedder", lambda _: FakeEmbedder())
    connection, _ = indexed
    scope = dict(store_id="one", language="fr", as_of=date(2026, 8, 1))
    # This fixture has no literal match for the query. The matching dense
    # representation supplies the result instead.
    dense = configured_search_policy(connection, "mots différents", **scope)
    assert [clause.clause_id for clause in dense] == ["fr-current"]
    assert configured_search_policy(connection, "parcel", **scope) == []


def test_default_titan_selects_citations_and_preserves_a_genuine_refusal(indexed, monkeypatch):
    from decisionops.llm import policy_models
    from decisionops.store.policy_search import configured_search_policy, index_policy_clauses

    class Selector:
        def score(self, query, passages):
            return [0.8 if query.startswith("mots") else 0.1] * len(passages)

    from evals.retrieval.policy_titan_retest import load_protocol

    monkeypatch.delenv("COMMERCE_POLICY_SEARCH_MODE", raising=False)
    monkeypatch.setenv("COMMERCE_POLICY_RERANKER_DIR", "/model")
    monkeypatch.setattr(
        policy_models, "frozen_policy_selector", lambda _: (load_protocol(), Selector())
    )
    monkeypatch.setattr(policy_models, "BedrockEmbedder", lambda *_: FakeEmbedder())
    connection, _ = indexed
    scope = dict(store_id="one", language="fr", as_of=date(2026, 8, 1))
    assert [
        clause.clause_id
        for clause in configured_search_policy(connection, "mots différents", **scope)
    ] == ["fr-current"]
    # The selector has sufficient evidence to refuse despite a lexical match.
    assert configured_search_policy(connection, "colis endommagés", **scope) == []

    class Unavailable(FakeEmbedder):
        def embed_query(self, query):
            from botocore.exceptions import EndpointConnectionError

            raise EndpointConnectionError(endpoint_url="https://bedrock.invalid")

    monkeypatch.setattr(policy_models, "BedrockEmbedder", lambda *_: Unavailable())
    assert [
        clause.clause_id
        for clause in configured_search_policy(connection, "colis endommagés", **scope)
    ] == ["fr-current"]
    indexed_clause = replace(indexed[1], clause_id="incomplete-clause")
    index_policy_clauses(connection, [indexed_clause])
    assert len(configured_search_policy(connection, "colis endommagés", **scope)) == 2


def test_an_unreachable_reranker_service_falls_back_to_full_text(indexed, monkeypatch):
    from decisionops.llm import policy_models
    from decisionops.store.policy_search import configured_search_policy

    def unavailable(url):
        raise OSError("Reranker service unavailable")

    monkeypatch.delenv("COMMERCE_POLICY_SEARCH_MODE", raising=False)
    monkeypatch.delenv("COMMERCE_POLICY_RERANKER_DIR", raising=False)
    monkeypatch.setenv("COMMERCE_POLICY_RERANKER_URL", "http://reranker:8780")
    monkeypatch.setattr(policy_models, "remote_policy_selector", unavailable)
    monkeypatch.setattr(policy_models, "BedrockEmbedder", lambda *_: FakeEmbedder())
    connection, _ = indexed
    scope = dict(store_id="one", language="fr", as_of=date(2026, 8, 1))
    assert [
        clause.clause_id
        for clause in configured_search_policy(connection, "colis endommagés", **scope)
    ] == ["fr-current"]


def test_the_service_url_selects_citations_like_the_in_process_model(indexed, monkeypatch):
    from decisionops.llm import policy_models
    from decisionops.store.policy_search import configured_search_policy
    from evals.retrieval.policy_titan_retest import load_protocol

    class Remote:
        def score(self, query, passages):
            return [0.8 if query.startswith("mots") else 0.1] * len(passages)

    monkeypatch.delenv("COMMERCE_POLICY_SEARCH_MODE", raising=False)
    monkeypatch.delenv("COMMERCE_POLICY_RERANKER_DIR", raising=False)
    monkeypatch.setenv("COMMERCE_POLICY_RERANKER_URL", "http://reranker:8780")
    monkeypatch.setattr(
        policy_models, "remote_policy_selector", lambda url: (load_protocol(), Remote())
    )
    monkeypatch.setattr(policy_models, "BedrockEmbedder", lambda *_: FakeEmbedder())
    connection, _ = indexed
    scope = dict(store_id="one", language="fr", as_of=date(2026, 8, 1))
    assert [
        clause.clause_id
        for clause in configured_search_policy(connection, "mots différents", **scope)
    ] == ["fr-current"]
    assert configured_search_policy(connection, "colis endommagés", **scope) == []

"""Read-only scoped policy retrieval and a separate, idempotent corpus indexer."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, fields, replace
from datetime import date
import json
from math import isfinite
import os
from pathlib import Path
import tomllib
from typing import Literal, Protocol

import httpx

from sqlalchemy import text
from sqlalchemy.engine import Connection


DEFAULT_CORPUS = Path(__file__).resolve().parents[2] / "data" / "policies" / "v2" / "clauses.jsonl"
TEXT_CONFIGURATIONS = {"en": "pg_catalog.english", "fr": "pg_catalog.french"}
EMBEDDING_DIMENSIONS = 1024
QUERY_LIMIT = 2000


class PolicyEmbedder(Protocol):
    @property
    def model_id(self) -> str: ...

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, query: str) -> list[float]: ...


class PolicyReranker(Protocol):
    def score(self, query: str, passages: list[str]) -> list[float]: ...


@dataclass(frozen=True)
class PolicyClause:
    clause_id: str
    document: str
    document_title: str
    section: str
    title: str
    text: str
    store_id: str
    language: str
    version: int
    effective_from: date
    parent_section: str | None = None
    parent_text: str | None = None
    authoritative: bool = True

    def citation(self) -> dict:
        return {
            **asdict(self),
            "effective_from": self.effective_from.isoformat(),
            "href": f"/api/policies/v2/{self.clause_id}",
        }

    def passage(self, headers: bool) -> str:
        body = f"{self.title}\n{self.text}"
        if not headers:
            return body
        return (
            f"{self.document_title}\n{self.section}\n{self.store_id}\n"
            f"v{self.version}\n{self.effective_from.isoformat()}\n{body}"
        )


CLAUSE_FIELDS = tuple(field.name for field in fields(PolicyClause))
CLAUSE_SELECT = ", ".join(CLAUSE_FIELDS)
CLAUSE_TABLE = "commerce_policy_clauses"


@dataclass(frozen=True)
class SearchOptions:
    mode: Literal["lexical", "dense", "hybrid"] = "lexical"
    headers: bool = False
    rerank: bool = False
    parent: bool = False
    candidate_limit: int = 30
    min_dense_similarity: float | None = None
    min_rerank_score: float | None = None
    min_lexical_terms: int = 1

    def __post_init__(self):
        if self.mode not in ("lexical", "dense", "hybrid"):
            raise ValueError("Invalid policy search mode")
        minimum_candidates = 20 if self.rerank else 1
        if not minimum_candidates <= self.candidate_limit <= 50:
            raise ValueError("Invalid policy candidate pool for the selected ranking mode")
        if self.min_dense_similarity is not None and not -1 <= self.min_dense_similarity <= 1:
            raise ValueError("Invalid policy cosine similarity threshold")
        if self.min_rerank_score is not None and (
            not self.rerank or not isfinite(self.min_rerank_score)
        ):
            raise ValueError("Policy reranker threshold requires reranking and a finite score")
        if not 1 <= self.min_lexical_terms <= 10:
            raise ValueError("Policy lexical overlap must be between one and ten terms")

    @classmethod
    def from_env(cls):
        def threshold(name):
            value = os.getenv("COMMERCE_POLICY_" + name)
            return float(value) if value else None

        mode = os.getenv("COMMERCE_POLICY_SEARCH_MODE", "titan")
        return cls(
            mode="lexical" if mode in {"auto", "titan"} else mode,
            headers=os.getenv("COMMERCE_POLICY_HEADERS") == "1",
            rerank=os.getenv("COMMERCE_POLICY_RERANK") == "1",
            parent=os.getenv("COMMERCE_POLICY_PARENT") == "1",
            candidate_limit=int(os.getenv("COMMERCE_POLICY_CANDIDATES", "30")),
            min_dense_similarity=threshold("MIN_DENSE_SIMILARITY"),
            min_rerank_score=threshold("MIN_RERANK_SCORE"),
            min_lexical_terms=int(os.getenv("COMMERCE_POLICY_MIN_LEXICAL_TERMS", "2")),
        )


def load_policy_clauses(path: Path = DEFAULT_CORPUS) -> list[PolicyClause]:
    def parse(line):
        data = json.loads(line)
        data["effective_from"] = date.fromisoformat(data["effective_from"])
        return PolicyClause(**data)

    with Path(path).open(encoding="utf-8") as corpus:
        return [parse(line) for line in corpus if line.strip()]


def _vector_namespace(connection: Connection) -> str:
    namespace = connection.exec_driver_sql(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON e.extnamespace=n.oid "
        "WHERE e.extname='vector'"
    ).scalar_one()
    return connection.dialect.identifier_preparer.quote_schema(namespace)


def _vector_literal(vector: Sequence[float]) -> str:
    if (
        len(vector) != EMBEDDING_DIMENSIONS
        or not all(isfinite(value) and abs(value) <= 65504 for value in vector)
        or not any(abs(value) >= 2**-24 for value in vector)
    ):
        raise ValueError("Invalid policy embedding")
    return json.dumps([float(value) for value in vector], separators=(",", ":"), allow_nan=False)


def index_policy_clauses(
    connection: Connection,
    clauses: Iterable[PolicyClause],
    *,
    embedder: PolicyEmbedder | None = None,
) -> None:
    """Insert stable source rows and optionally populate both embedding variants."""
    clauses = list(clauses)
    if not clauses:
        return
    vector = _vector_namespace(connection)
    params = [
        {
            **asdict(clause),
            "contextual_passage": clause.passage(headers=True),
            "embedding_model": None,
            "embedding": None,
            "contextual_embedding": None,
        }
        for clause in clauses
    ]
    if embedder is not None:
        for start in range(0, len(clauses), 16):
            batch = clauses[start : start + 16]
            texts = [clause.passage(headers) for clause in batch for headers in (False, True)]
            vectors = embedder.embed_documents(texts)
            if len(vectors) != len(texts):
                raise ValueError("Policy embedding batch has the wrong number of vectors")
            for row, plain, contextual in zip(
                params[start : start + 16], vectors[::2], vectors[1::2], strict=True
            ):
                row.update(
                    embedding_model=embedder.model_id,
                    embedding=_vector_literal(plain),
                    contextual_embedding=_vector_literal(contextual),
                )
    identity = " AND ".join(
        f"{CLAUSE_TABLE}.{field} IS NOT DISTINCT FROM excluded.{field}"
        for field in (*CLAUSE_FIELDS[1:], "contextual_passage")
    )
    values = ", ".join(f":{field}" for field in CLAUSE_FIELDS)
    statement = text(f"""
        INSERT INTO {CLAUSE_TABLE} (
            {CLAUSE_SELECT}, contextual_passage, embedding_model, embedding, contextual_embedding
        ) VALUES (
            {values}, :contextual_passage, :embedding_model,
            CAST(:embedding AS {vector}.halfvec), CAST(:contextual_embedding AS {vector}.halfvec)
        )
        ON CONFLICT (clause_id) DO UPDATE SET
            embedding_model = coalesce(excluded.embedding_model, {CLAUSE_TABLE}.embedding_model),
            embedding = coalesce(excluded.embedding, {CLAUSE_TABLE}.embedding),
            contextual_embedding = coalesce(
                excluded.contextual_embedding, {CLAUSE_TABLE}.contextual_embedding
            )
        WHERE {identity}
    """)
    with connection.begin_nested():
        result = connection.execute(statement, params)
        if result.rowcount != len(params):
            raise ValueError("Policy clause IDs are immutable; assign a new ID to changed text")


def get_policy_clause(
    connection: Connection, clause_id: str, *, store_id: str
) -> PolicyClause | None:
    """Look up a historical or current source by its immutable store-scoped ID."""
    result = (
        connection.execute(
            text(f"""
            SELECT {CLAUSE_SELECT} FROM {CLAUSE_TABLE}
            WHERE authoritative AND store_id = :store_id AND clause_id = :clause_id
        """),
            {"store_id": store_id, "clause_id": clause_id},
        )
        .mappings()
        .one_or_none()
    )
    return PolicyClause(**result) if result is not None else None


ACTIVE_VERSION = text(f"""
    SELECT version, effective_from FROM {CLAUSE_TABLE}
    WHERE authoritative AND store_id = :store_id AND effective_from <= :as_of
    ORDER BY effective_from DESC, version DESC LIMIT 1
""")
SCOPE = """
    authoritative AND store_id = :store_id AND language = :language
    AND version = :version AND effective_from = :effective_from
"""


def _lexical_candidates(connection, query, options, params):
    column = "contextual_lexical" if options.headers else "lexical"
    return (
        connection.execute(
            text(f"""
            WITH query_lexemes AS (
                SELECT tsvector_to_array(to_tsvector(CAST(:config AS regconfig), :query)) AS terms
            ), query_match AS (
                SELECT terms, CAST(
                    array_to_string(ARRAY(SELECT quote_literal(term) FROM unnest(terms) term), ' | ')
                    AS tsquery
                ) AS expression
                FROM query_lexemes WHERE cardinality(terms) > 0
            )
            SELECT {CLAUSE_SELECT} FROM {CLAUSE_TABLE} CROSS JOIN query_match
            WHERE {SCOPE} AND {column} @@ expression
                AND cardinality(ARRAY(
                    SELECT unnest(terms) INTERSECT SELECT unnest(tsvector_to_array({column}))
                )) >= :min_terms
            ORDER BY ts_rank_cd({column}, expression, 32) DESC, clause_id
            LIMIT :candidate_limit
        """),
            {
                **params,
                "config": TEXT_CONFIGURATIONS[params["language"]],
                "query": query,
                "min_terms": options.min_lexical_terms,
            },
        )
        .mappings()
        .all()
    )


def _dense_candidates(connection, query, options, params, embedder):
    vector = _vector_namespace(connection)
    column = "contextual_embedding" if options.headers else "embedding"
    distance = f"{column} OPERATOR({vector}.<=>) CAST(:vector AS {vector}.halfvec)"
    literal = _vector_literal(embedder.embed_query(query))
    # Iterative scans account for HNSW applying store/version/language predicates after
    # probing the index. Scope predicates stay inside the candidate query.
    connection.exec_driver_sql("SET LOCAL hnsw.iterative_scan = strict_order")
    return (
        connection.execute(
            text(f"""
            WITH nearest AS MATERIALIZED (
                SELECT {CLAUSE_SELECT}, {distance} AS distance
                FROM {CLAUSE_TABLE}
                WHERE {SCOPE} AND {column} IS NOT NULL AND embedding_model = :embedding_model
                ORDER BY {distance} FETCH FIRST (:candidate_limit) ROWS WITH TIES
            )
            SELECT {CLAUSE_SELECT} FROM nearest WHERE distance <= :max_distance
            ORDER BY distance, clause_id LIMIT :candidate_limit
        """),
            {
                **params,
                "vector": literal,
                "embedding_model": embedder.model_id,
                "max_distance": 2
                if options.min_dense_similarity is None
                else 1 - options.min_dense_similarity,
            },
        )
        .mappings()
        .all()
    )


def reciprocal_rank_fusion(*rankings: Sequence[str]) -> list[str]:
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, clause_id in enumerate(ranking, start=1):
            scores[clause_id] += 1 / (60 + rank)
    return sorted(scores, key=lambda clause_id: (-scores[clause_id], clause_id))


def search_policy(
    connection: Connection,
    query: str,
    *,
    store_id: str,
    language: str,
    as_of: date,
    policy_version: int | None = None,
    options: SearchOptions = SearchOptions(),
    embedder: PolicyEmbedder | None = None,
    reranker: PolicyReranker | None = None,
    limit: int = 5,
) -> list[PolicyClause]:
    """Return citations from one active policy edition, or an empty list on no evidence."""
    if language not in TEXT_CONFIGURATIONS or not store_id or type(as_of) is not date:
        raise ValueError("Policy search requires a store, an en/fr language, and a case date")
    query = query.strip()
    if len(query) > QUERY_LIMIT:
        raise ValueError("Policy query is too long")
    if limit <= 0 or not any(character.isalnum() for character in query):
        return []
    edition = (
        connection.execute(ACTIVE_VERSION, {"store_id": store_id, "as_of": as_of})
        .mappings()
        .one_or_none()
    )
    if edition is None or policy_version is not None and policy_version != edition["version"]:
        return []
    params = {
        **edition,
        "store_id": store_id,
        "language": language,
        "candidate_limit": options.candidate_limit,
    }
    rankings = []
    if options.mode in ("dense", "hybrid"):
        if embedder is None:
            raise ValueError("Dense policy search requires a configured embedding model")
        rankings.append(_dense_candidates(connection, query, options, params, embedder))
    if options.mode in ("lexical", "hybrid"):
        rankings.append(_lexical_candidates(connection, query, options, params))
    rows = {row["clause_id"]: row for ranking in rankings for row in ranking}
    ids = reciprocal_rank_fusion(*[[row["clause_id"] for row in rank] for rank in rankings])
    candidates = [PolicyClause(**rows[clause_id]) for clause_id in ids[: options.candidate_limit]]
    if options.rerank and candidates:
        if reranker is None:
            raise ValueError("Policy reranking requires a configured cross-encoder")
        candidates = rank_policy_passages(
            query, candidates, reranker, headers=options.headers, cutoff=options.min_rerank_score
        )
    results = candidates[:limit]
    if options.parent:
        return results
    return [replace(clause, parent_section=None, parent_text=None) for clause in results]


def rank_policy_passages(query, candidates, reranker, *, headers=False, cutoff=None):
    if not candidates:
        return []
    scores = reranker.score(query, [clause.passage(headers) for clause in candidates])
    if len(scores) != len(candidates) or not all(isfinite(score) for score in scores):
        raise ValueError("Policy reranker returned invalid scores")
    ranked = sorted(zip(scores, candidates, strict=True), key=lambda item: -item[0])
    return [clause for score, clause in ranked if cutoff is None or score >= cutoff]


def _titan_policy_search(connection, query, scope, settings):
    from decisionops.llm.policy_models import (
        BedrockEmbedder,
        frozen_policy_selector,
        remote_policy_selector,
    )
    from decisionops.llm.public_bedrock import (
        PublicBedrockEmbedder,
        local_bedrock,
        public_demo,
        public_models,
    )

    from decisionops.llm import profiles

    if scope["limit"] <= 0:
        return []
    if not profiles.active().dense_policy_lookup:
        # The dense index is built with Titan embeddings. Under a profile without them, the lexical stage and the
        # local reranker answer, which is the same path as when no reranker is configured.
        return None
    if not (settings.reranker_dir or settings.reranker_url) or (
        public_demo() and not public_models()
    ):
        return None
    edition = connection.execute(ACTIVE_VERSION, scope).mappings().one_or_none()
    if edition is None:
        return []
    if scope["policy_version"] is not None and scope["policy_version"] != edition["version"]:
        return []
    if settings.reranker_url:
        protocol, reranker = remote_policy_selector(settings.reranker_url)
    else:
        protocol, reranker = frozen_policy_selector(Path(settings.reranker_dir).expanduser())
    embedder = (
        PublicBedrockEmbedder()
        if public_demo() or local_bedrock()
        else BedrockEmbedder(protocol["region"], protocol["embedding"])
    )
    complete_index = connection.scalar(
        text(f"""
            SELECT count(*) > 0
                AND bool_and(embedding_model IS NOT DISTINCT FROM :model AND embedding IS NOT NULL)
            FROM {CLAUSE_TABLE} WHERE {SCOPE}
        """),
        {**scope, **edition, "model": embedder.model_id},
    )
    if not complete_index:
        return None

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        candidates = search_policy(
            connection,
            query,
            **{**scope, "limit": protocol["candidates"]},
            embedder=embedder,
            options=SearchOptions(mode="dense"),
        )
    except (BotoCoreError, ClientError, OSError, ValueError):
        return None
    try:
        ranked = rank_policy_passages(query, candidates, reranker, cutoff=protocol["cutoff"])
    except Exception:
        # Keep policy lookup available if the optional local model cannot score.
        return None
    return ranked[: min(scope["limit"], protocol["quote_cap"])]


def configured_search_policy(
    connection: Connection,
    query: str,
    *,
    store_id: str,
    language: str,
    as_of: date,
    policy_version: int | None = None,
    limit: int = 5,
) -> list[PolicyClause]:
    from decisionops.llm.policy_models import PolicyModelSettings
    from decisionops.llm.public_bedrock import (
        control_engine,
        local_bedrock,
        public_demo,
        public_models,
    )
    from sqlalchemy.exc import SQLAlchemyError

    options = SearchOptions.from_env()
    settings = PolicyModelSettings.from_env()
    scope = dict(
        store_id=store_id,
        language=language,
        as_of=as_of,
        policy_version=policy_version,
        limit=limit,
    )
    mode = (
        "titan"
        if public_demo() or local_bedrock()
        else os.getenv("COMMERCE_POLICY_SEARCH_MODE", "titan")
    )
    if mode == "titan":
        try:
            if public_demo():
                result = None
                if public_models() and (settings.reranker_dir or settings.reranker_url):
                    from decisionops.domain.policy_binding import DEMO_POLICY

                    if store_id == DEMO_POLICY["store_id"]:
                        # Only this fixed fictional edition is shared among visitors.
                        public_scope = dict(scope, policy_version=DEMO_POLICY["version"])
                        if policy_version in (None, public_scope["policy_version"]):
                            with control_engine().connect() as shared:
                                result = _titan_policy_search(shared, query, public_scope, settings)
            else:
                result = _titan_policy_search(connection, query, scope, settings)
        except (ImportError, KeyError, OSError, SQLAlchemyError, ValueError):
            result = None
        if result is not None:
            return result
        return search_policy(connection, query, **scope, options=SearchOptions(min_lexical_terms=2))
    if mode == "auto":
        if settings.embedding_provider == "ollama":
            embedder = settings.embedder()
            indexed = connection.scalar(
                text(f"""
                    SELECT EXISTS (
                        SELECT 1 FROM {CLAUSE_TABLE}
                        WHERE store_id=:store AND language=:language AND embedding_model=:model
                        AND version=coalesce(:version, version) AND effective_from <= :as_of
                        AND authoritative AND embedding IS NOT NULL
                    )
                """),
                {
                    "store": store_id,
                    "language": language,
                    "model": embedder.model_id,
                    "version": policy_version,
                    "as_of": as_of,
                },
            )
            if indexed:
                default = tomllib.loads(DEFAULT_CORPUS.with_name("product-search.toml").read_text())
                try:
                    return search_policy(
                        connection,
                        query,
                        **scope,
                        embedder=embedder,
                        options=SearchOptions(
                            mode=default["mode"],
                            min_dense_similarity=default["min_dense_similarity"],
                        ),
                    )
                except httpx.HTTPError:
                    # Default stays available if the optional local model goes offline.
                    pass
        return search_policy(connection, query, **scope, options=SearchOptions(min_lexical_terms=2))
    return search_policy(
        connection,
        query,
        **scope,
        options=options,
        embedder=settings.embedder() if options.mode != "lexical" else None,
        reranker=settings.reranker() if options.rerank else None,
    )

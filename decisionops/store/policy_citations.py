"""Read-only retrieval of versioned policy clauses for staff explanations."""

from collections import Counter
from dataclasses import asdict, dataclass
from functools import cache
import hashlib
from pathlib import Path
import re

from langchain_core.embeddings import Embeddings
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from decisionops.domain.policy_binding import DEMO_POLICY, replacement_clause_id

POLICY_DIR = Path(__file__).resolve().parents[2] / "data" / "policies"
SECTION = re.compile(r"^## §([0-9.]+) (.+)$", re.MULTILINE)
STOP_WORDS = frozenset(
    "a an and are as at be by can do does for from how i in is it my of on or that the their them this to was were what when who will with you your".split()
)

REPLACEMENT_DOCUMENT = "replacement-and-returns-v1"


@dataclass(frozen=True)
class Clause:
    document: str
    section: str
    title: str
    text: str

    @property
    def href(self):
        return f"/api/policies/{self.document}/{self.section}"

    def citation(self):
        return {**asdict(self), "href": self.href}


@cache
def clauses():
    rows = []
    for path in sorted(POLICY_DIR.glob("*.md")):
        document = path.read_text(encoding="utf-8")
        headings = list(SECTION.finditer(document))
        for index, heading in enumerate(headings):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(document)
            rows.append(Clause(path.stem, *heading.groups(), document[heading.end() : end].strip()))
    return tuple(rows)


def get_clause(document, section):
    return next(
        (
            clause
            for clause in clauses()
            if (clause.document, clause.section) == (document, section)
        ),
        None,
    )


def terms(value):
    return [word for word in re.findall(r"[^\W_]+", value.casefold()) if word not in STOP_WORDS]


def passage(clause):
    return f"{clause.title} {clause.text}"


class PolicyEmbeddings(Embeddings):
    """Fixed local word features. No model or service is required."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(value) for value in texts]

    def embed_query(self, text: str) -> list[float]:
        vector = [0.0] * 512
        for word, count in Counter(terms(text)).items():
            digest = hashlib.blake2s(word.encode(), digest_size=2).digest()
            bucket = int.from_bytes(digest, "big")
            vector[bucket % len(vector)] += (1 if bucket < 32768 else -1) * count**0.5
        return vector


@cache
def vector_rows(corpus):
    vectors = PolicyEmbeddings().embed_documents([passage(clause) for clause in corpus])
    return tuple(str(vector) for vector in vectors)


def vector_search(connection, query, corpus, limit):
    vector = PolicyEmbeddings().embed_query(query)
    if not any(vector):
        return []
    # Quote the catalog-provided namespace so vector works outside the DB search path.
    namespace = connection.exec_driver_sql(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON e.extnamespace = n.oid "
        "WHERE e.extname = 'vector'"
    ).scalar_one_or_none()
    if namespace is None:
        return None
    schema = connection.dialect.identifier_preparer.quote_schema(namespace)
    vectors = vector_rows(corpus)
    values = ", ".join(f"({index}, :clause_{index})" for index in range(len(vectors)))
    # Bind every vector. Only the quoted extension namespace and generated row slots enter SQL.
    query_sql = text(
        f"SELECT idx FROM (VALUES {values}) AS clauses(idx, features) "
        f"ORDER BY CAST(features AS {schema}.vector) OPERATOR({schema}.<=>) "
        f"CAST(:query AS {schema}.vector), idx LIMIT :limit"
    )
    params = {f"clause_{index}": value for index, value in enumerate(vectors)}
    return [
        corpus[idx]
        for idx in connection.scalars(query_sql, dict(params, query=str(vector), limit=limit))
    ]


def search(query, connection=None, *, limit=3, document=None):
    """Return ranked clause objects and the backend used."""
    tokens = set(terms(query))
    corpus = tuple(clause for clause in clauses() if document in (None, clause.document))
    if limit <= 0 or not tokens or not corpus:
        return [], "lexical"
    if connection is not None:
        try:
            # An optional retrieval error must leave the staff read transaction usable.
            with connection.begin_nested():
                ranked = vector_search(connection, query, corpus, limit)
            if ranked is not None:
                return ranked, "pgvector"
        except SQLAlchemyError:
            pass
    scored = [
        (
            2 * len(tokens.intersection(terms(clause.title)))
            + len(tokens.intersection(terms(clause.text))),
            clause,
        )
        for clause in corpus
    ]
    ranked = sorted(scored, key=lambda match: (-match[0], match[1].document, match[1].section))
    return [clause for score, clause in ranked[:limit] if score > 0], "lexical"


def cite_policy_check(connection, records, items, permitted, observed_at):
    """Describe a recorded result only when the matching rule and document are known."""
    if len(records) != 1 or any(records[0].get(key) != value for key, value in DEMO_POLICY.items()):
        return None
    over_limit = sum(items.values()) > DEMO_POLICY["max_units"]
    if permitted is not (not over_limit):
        return None
    query, section = (
        ("replacement quantity limit maximum units exceed the cap", "3.2")
        if over_limit
        else ("confirmed loss replacement paid fully shipped order carrier evidence", "3.1")
    )
    if connection is not None:
        from decisionops.store.policy_search import get_policy_clause

        current = get_policy_clause(
            connection,
            replacement_clause_id(section),
            store_id=DEMO_POLICY["store_id"],
        )
        if current is not None:
            return {"observed_at": observed_at, "citation": current.citation()}
    candidates, _ = search(query, connection, document=REPLACEMENT_DOCUMENT)
    clause = next((candidate for candidate in candidates if candidate.section == section), None)
    if clause is None:
        return None
    return {"observed_at": observed_at, "citation": clause.citation()}


def cite_assessment(connection, assessment, items):
    for tool in assessment.get("read_tools", []):
        if tool.get("requirement") == "policy_permits" and tool.get("status") == "success":
            return cite_policy_check(
                connection,
                tool.get("details", {}).get("records", []),
                items,
                tool.get("value"),
                tool.get("observed_at"),
            )
    return None

"""Store independently indexed multilingual policy clauses."""

from alembic import op
import sqlalchemy as sa


revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    # Keep the extension outside isolated application schemas. Existing installations may
    # already have installed it in a different shared schema.
    connection = op.get_bind()
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    namespace = connection.exec_driver_sql(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON e.extnamespace=n.oid "
        "WHERE e.extname='vector'"
    ).scalar_one()
    vector = connection.dialect.identifier_preparer.quote_schema(namespace)
    op.execute(
        sa.text(
            f"""
            CREATE TABLE commerce_policy_clauses (
                clause_id varchar PRIMARY KEY,
                document varchar NOT NULL,
                document_title varchar NOT NULL,
                section varchar NOT NULL,
                title varchar NOT NULL,
                text varchar NOT NULL,
                store_id varchar NOT NULL,
                language varchar(2) NOT NULL CHECK (language IN ('en', 'fr')),
                version integer NOT NULL CHECK (version > 0),
                effective_from date NOT NULL,
                parent_section varchar,
                parent_text varchar,
                authoritative boolean NOT NULL,
                contextual_passage varchar NOT NULL,
                embedding_model varchar,
                embedding {vector}.halfvec(1024),
                contextual_embedding {vector}.halfvec(1024),
                CHECK ((parent_section IS NULL) = (parent_text IS NULL)),
                CHECK ((embedding_model IS NULL) = (embedding IS NULL)),
                CHECK ((embedding_model IS NULL) = (contextual_embedding IS NULL)),
                lexical tsvector GENERATED ALWAYS AS (
                    to_tsvector(
                        CASE language WHEN 'fr' THEN 'pg_catalog.french'::regconfig
                                      ELSE 'pg_catalog.english'::regconfig END,
                        title || ' ' || text
                    )
                ) STORED NOT NULL,
                contextual_lexical tsvector GENERATED ALWAYS AS (
                    to_tsvector(
                        CASE language WHEN 'fr' THEN 'pg_catalog.french'::regconfig
                                      ELSE 'pg_catalog.english'::regconfig END,
                        contextual_passage
                    )
                ) STORED NOT NULL
            )
            """
        )
    )
    op.execute(
        "CREATE INDEX commerce_policy_clauses_scope ON commerce_policy_clauses "
        "(store_id, effective_from DESC, version DESC, language) WHERE authoritative"
    )
    for column in ("lexical", "contextual_lexical"):
        op.execute(
            f"CREATE INDEX commerce_policy_clauses_{column}_gin "
            f"ON commerce_policy_clauses USING gin ({column}) WHERE authoritative"
        )
    for column in ("embedding", "contextual_embedding"):
        op.execute(
            f"CREATE INDEX commerce_policy_clauses_{column}_hnsw "
            f"ON commerce_policy_clauses USING hnsw ({column} {vector}.halfvec_cosine_ops) "
            f"WHERE authoritative AND {column} IS NOT NULL"
        )


def downgrade():
    op.drop_table("commerce_policy_clauses")

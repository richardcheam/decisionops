"""Prepare the public demo's shared fictional Titan index under the public model cap."""

from sqlalchemy import text

from decisionops.domain.policy_binding import DEMO_POLICY
from decisionops.llm.public_bedrock import PublicBedrockEmbedder, control_engine, metered_bedrock
from decisionops.store.policy_search import index_policy_clauses, load_policy_clauses


def main():
    if not metered_bedrock():
        raise SystemExit("Public Bedrock must be enabled to build the shared policy index.")
    clauses = [
        clause
        for clause in load_policy_clauses()
        if (clause.store_id, clause.version) == (DEMO_POLICY["store_id"], DEMO_POLICY["version"])
    ]
    embedder = PublicBedrockEmbedder()
    with control_engine().begin() as connection:
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(1280194370, 26)")
        indexed = connection.scalar(
            text(
                "SELECT count(*) FROM commerce_policy_clauses WHERE store_id=:store "
                "AND version=:version AND embedding_model=:model "
                "AND embedding IS NOT NULL AND contextual_embedding IS NOT NULL"
            ),
            {
                "store": DEMO_POLICY["store_id"],
                "version": DEMO_POLICY["version"],
                "model": embedder.model_id,
            },
        )
        if indexed != len(clauses):
            index_policy_clauses(connection, clauses, embedder=embedder)
    print(f"Indexed {len(clauses)} fictional policy clauses.")


if __name__ == "__main__":
    main()

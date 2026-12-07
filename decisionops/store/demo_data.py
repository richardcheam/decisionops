"""Age and reset controls for a database dedicated to the fictional store."""

from datetime import timedelta

import sqlalchemy as sa

from decisionops.domain.cases import clock
from decisionops.store.delivery import _lock
from decisionops.store import schema as db
from decisionops.store.delivery_seed import COMPACT_ORDERS_BY_VERSION, STORE_ID, SWEEP_SEED_ID
from decisionops.store.portfolio_seed import seed
from decisionops.store.recording_seed import SEED_ID as RECORDING_SEED_ID

RESETTABLE_SEEDS = (*COMPACT_ORDERS_BY_VERSION, SWEEP_SEED_ID)


def status(connection):
    seeded_at = connection.execute(
        sa.select(sa.func.max(db.seed_versions.c.created_at)).where(
            db.seed_versions.c.id.in_(RESETTABLE_SEEDS)
        )
    ).scalar_one()
    return {
        "seeded_at": seeded_at,
        "aging": bool(seeded_at and clock(connection) - seeded_at > timedelta(hours=20)),
    }


def reset(connection, engine):
    _lock(connection, STORE_ID)
    tables = sorted(
        (table for table in db.metadata.tables.values() if table is not db.public_model_budget),
        key=lambda table: table.name,
    )
    quote = connection.dialect.identifier_preparer.format_table
    names = ", ".join(map(quote, tables))
    connection.exec_driver_sql(f"LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE")
    versions = set(connection.execute(sa.select(db.seed_versions.c.id)).scalars())
    recording = versions == {SWEEP_SEED_ID, RECORDING_SEED_ID}
    if not recording and (not versions or versions.difference(RESETTABLE_SEEDS)):
        raise ValueError("This database is not a dedicated delivery demo.")
    for table in tables:
        if (
            "store_id" in table.c
            and connection.execute(
                sa.select(1)
                .select_from(table)
                .where(table.c.store_id.is_distinct_from(STORE_ID))
                .limit(1)
            ).first()
        ):
            raise ValueError("This database contains data from another store.")

    now = clock(connection)
    connection.exec_driver_sql(f"TRUNCATE TABLE {names} RESTRICT")
    seed(engine, now, recording=recording, connection=connection)
    return {**status(connection), "clock": now}


if __name__ == "__main__":
    from decisionops.store.database import database_engine

    engine = database_engine()
    try:
        with engine.begin() as connection:
            reset(connection, engine)
    finally:
        engine.dispose()

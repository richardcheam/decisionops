"""Environment URL, avoiding credentials committed in alembic.ini."""

from alembic import context
from decisionops.store.database import database_engine
from decisionops.store.schema import HalfVector, metadata


def run(connection):
    # The migration shares pgvector across application schemas.
    connection.dialect.ischema_names = {
        **connection.dialect.ischema_names,
        "halfvec": HalfVector,
        "public.halfvec": HalfVector,
    }
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    run(connection)
else:
    engine = database_engine()
    with engine.connect() as connection:
        run(connection)
    engine.dispose()

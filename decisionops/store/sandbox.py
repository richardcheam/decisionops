"""PostgreSQL admission, expiry and isolated fictional business schemas."""

from contextlib import contextmanager
from datetime import timedelta
from hashlib import sha256
import os
from pathlib import Path
import re
from secrets import token_urlsafe
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from decisionops.store.database import database_engine
from decisionops.store.schema_readiness import SUPPORTED_REVISION, validate_readiness

STORE_ID = "demo-store"
SESSION_TABLE = "public.commerce_demo_sessions"
RATE_TABLE = "public.commerce_demo_rates"
ADMISSION_LOCK = "SELECT pg_advisory_xact_lock(1280194370, 126)"
SCHEMA_NAME = re.compile(r"visitor_[0-9a-f]{32}")
COOKIE_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


class SandboxLimit(Exception):
    def __init__(self, detail, retry_after):
        super().__init__(detail)
        self.retry_after = retry_after


def _limit(name, default, minimum, maximum):
    value = int(os.environ.get("COMMERCE_SANDBOX_" + name, default))
    if not minimum <= value <= maximum:
        raise ValueError(f"Sandbox {name} must be between {minimum} and {maximum}")
    return value


def sandbox_control_engine():
    url = os.environ.get("COMMERCE_SANDBOX_DATABASE_URL")
    if not url:
        raise ValueError(
            "Set COMMERCE_SANDBOX_DATABASE_URL to the dedicated fictional demo database"
        )
    return database_engine(url)


def _digest(token):
    return (
        sha256(token.encode("ascii")).hexdigest() if COOKIE_TOKEN.fullmatch(token or "") else None
    )


class SandboxRegistry:
    def __init__(self, engine):
        self.engine = engine.execution_options(isolation_level="READ COMMITTED")
        self.lifetime = _limit("TTL_SECONDS", 10800, 60, 21600)
        self.capacity = _limit("MAX_ACTIVE", 8, 1, 32)
        self.creations = _limit("CREATIONS_PER_10_MINUTES", 12, 1, 100)
        self.requests = _limit("REQUESTS_PER_MINUTE", 180, 1, 1000)
        self.mutations = _limit("MUTATIONS_PER_MINUTE", 40, 1, 300)

    def initialize(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql(ADMISSION_LOCK)
            connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
            connection.exec_driver_sql(f"""
                CREATE TABLE IF NOT EXISTS {SESSION_TABLE} (
                    token_hash varchar(64) PRIMARY KEY,
                    schema_name varchar(40) UNIQUE NOT NULL,
                    revision varchar(32) NOT NULL,
                    expires_at timestamptz NOT NULL
                )
                """)
            connection.exec_driver_sql(f"""
                CREATE TABLE IF NOT EXISTS {RATE_TABLE} (
                    scope varchar(16) NOT NULL,
                    rate_key varchar(64) NOT NULL,
                    window_number bigint NOT NULL,
                    expires_at timestamptz NOT NULL,
                    hits integer NOT NULL,
                    PRIMARY KEY (scope, rate_key, window_number)
                )
                """)
            connection.exec_driver_sql("""
                CREATE TABLE IF NOT EXISTS public.commerce_demo_config (
                    singleton boolean PRIMARY KEY CHECK (singleton),
                    rate_salt uuid NOT NULL
                )
                """)
            connection.exec_driver_sql("""
                INSERT INTO public.commerce_demo_config VALUES (true, gen_random_uuid())
                ON CONFLICT DO NOTHING
                """)

    def ready(self):
        with self.engine.connect() as connection:
            return connection.exec_driver_sql("""
                SELECT to_regclass('public.commerce_demo_sessions') IS NOT NULL
                   AND to_regclass('public.commerce_demo_rates') IS NOT NULL
                   AND to_regclass('public.commerce_demo_config') IS NOT NULL
                   AND EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector')
                """).scalar_one()

    def business_engine(self, schema):
        if not SCHEMA_NAME.fullmatch(schema):
            raise ValueError("Invalid sandbox schema")
        # Per-request engines use no pool, so a connection cannot be reused under a different
        # schema. The search path intentionally excludes the control and private business tables.
        options = self.engine.url.query.get("options", "")
        url = self.engine.url.update_query_dict({"options": options + f" -csearch_path={schema}"})
        return database_engine(url, poolclass=NullPool)

    @staticmethod
    def _active(connection, digest):
        return (
            connection.exec_driver_sql(
                f"SELECT schema_name, expires_at FROM {SESSION_TABLE} "
                "WHERE token_hash=%s AND expires_at>clock_timestamp() AND revision=%s",
                (digest, SUPPORTED_REVISION),
            )
            .mappings()
            .one_or_none()
        )

    @staticmethod
    def _take(connection, scope, key, seconds, limit):
        return (
            connection.exec_driver_sql(
                f"""WITH bounds AS (
                SELECT floor(extract(epoch FROM statement_timestamp()) / %s)::bigint AS window_number
            )
            INSERT INTO {RATE_TABLE} AS rates (scope, rate_key, window_number, expires_at, hits)
            SELECT %s, %s, window_number, to_timestamp((window_number + 1) * %s), 1 FROM bounds
            ON CONFLICT (scope, rate_key, window_number) DO UPDATE SET hits = rates.hits + 1
            WHERE rates.hits < %s
            RETURNING hits""",
                (seconds, scope, key, seconds, limit),
            ).scalar_one_or_none()
            is not None
        )

    def session(self, token, *, request=False, mutation=False):
        digest = _digest(token)
        if digest is None:
            return None
        with self.engine.begin() as connection:
            active = self._active(connection, digest)
            if active is not None and request:
                permitted = self._take(connection, "api", digest, 60, self.requests)
                if permitted and mutation:
                    permitted = self._take(connection, "mutation", digest, 60, self.mutations)
                if not permitted:
                    raise SandboxLimit("Too many demo requests. Try again shortly.", 60)
            return active

    def create(self, token, client):
        with self.engine.begin() as connection:
            # A full burst queues at most eight successful fresh schemas behind
            # this lock. Allow time for their migrations while keeping a bound
            # below Caddy's public upstream header deadline.
            connection.exec_driver_sql("SET LOCAL statement_timeout='40s'")
            connection.exec_driver_sql(ADMISSION_LOCK)
            digest = _digest(token)
            if digest:
                active = self._active(connection, digest)
                if active:
                    return token, active["expires_at"], False
            client_key = connection.exec_driver_sql(
                "SELECT md5(rate_salt::text || %s) FROM public.commerce_demo_config", (client,)
            ).scalar_one()
            if not self._take(connection, "create", client_key, 600, self.creations):
                raise SandboxLimit("Too many demo sessions started. Try again shortly.", 600)
            self._cleanup(connection)
            if (
                connection.exec_driver_sql(f"SELECT count(*) FROM {SESSION_TABLE}").scalar_one()
                >= self.capacity
            ):
                # Commit the attempt to the shared rate limit even if the demo is full.
                return None, None, False
            token = token_urlsafe(32)
            digest = _digest(token)
            schema = "visitor_" + uuid4().hex
            self._seed(connection, schema)
            expires = connection.exec_driver_sql(
                f"INSERT INTO {SESSION_TABLE} VALUES (%s, %s, %s, clock_timestamp() + %s) "
                "RETURNING expires_at",
                (digest, schema, SUPPORTED_REVISION, timedelta(seconds=self.lifetime)),
            ).scalar_one()
            return token, expires, True

    def _seed(self, connection, schema):
        from decisionops.store.portfolio_seed import seed

        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, SUPPORTED_REVISION)
        validate_readiness(connection)
        seed(self.engine, connection=connection)

    def end(self, token):
        digest = _digest(token)
        if digest:
            with self.engine.begin() as connection:
                connection.exec_driver_sql(
                    f"UPDATE {SESSION_TABLE} SET expires_at=clock_timestamp() WHERE token_hash=%s",
                    (digest,),
                )

    def active_schemas(self):
        with self.engine.connect() as connection:
            return (
                connection.exec_driver_sql(
                    f"SELECT schema_name FROM {SESSION_TABLE} "
                    "WHERE expires_at>clock_timestamp() AND revision=%s ORDER BY expires_at",
                    (SUPPORTED_REVISION,),
                )
                .scalars()
                .all()
            )

    @contextmanager
    def worker_lease(self, schema):
        # Checkpoint setup creates indexes concurrently. An open control transaction
        # would hold a snapshot that blocks its own worker's setup.
        with self.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            acquired = connection.exec_driver_sql(
                "SELECT pg_try_advisory_lock(hashtextextended(%s, 26))", (schema,)
            ).scalar_one()
            try:
                active = (
                    acquired
                    and connection.exec_driver_sql(
                        f"SELECT 1 FROM {SESSION_TABLE} WHERE schema_name=%s "
                        "AND expires_at>clock_timestamp() AND revision=%s",
                        (schema, SUPPORTED_REVISION),
                    ).scalar_one_or_none()
                )
                yield self.business_engine(schema) if active else None
            finally:
                if acquired:
                    connection.exec_driver_sql(
                        "SELECT pg_advisory_unlock(hashtextextended(%s, 26))", (schema,)
                    )

    def cleanup(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql(ADMISSION_LOCK)
            self._cleanup(connection)

    @staticmethod
    def _cleanup(connection):
        from decisionops.agents.graph import graph_schema
        from decisionops.agents.checkpoints import adaptive_schema

        expired = (
            connection.exec_driver_sql(
                f"SELECT schema_name FROM {SESSION_TABLE} "
                "WHERE expires_at<=clock_timestamp() OR revision<>%s",
                (SUPPORTED_REVISION,),
            )
            .scalars()
            .all()
        )
        connection.exec_driver_sql("SET LOCAL lock_timeout='250ms'")
        for schema in expired:
            if not SCHEMA_NAME.fullmatch(schema):
                raise ValueError("Invalid recorded sandbox schema")
            if not connection.exec_driver_sql(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 26))", (schema,)
            ).scalar_one():
                continue
            try:
                with connection.begin_nested():
                    for namespace in (schema, graph_schema(schema), adaptive_schema(schema)):
                        connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{namespace}" CASCADE')
                    connection.exec_driver_sql(
                        f"DELETE FROM {SESSION_TABLE} WHERE schema_name=%s", (schema,)
                    )
            except OperationalError as error:
                # An API transaction admitted before expiry may still be closing.
                if getattr(error.orig, "sqlstate", None) != "55P03":
                    raise
        connection.exec_driver_sql(f"DELETE FROM {RATE_TABLE} WHERE expires_at<=clock_timestamp()")
        connection.exec_driver_sql("SET LOCAL lock_timeout=DEFAULT")

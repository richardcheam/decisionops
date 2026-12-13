"""The owner's showcase store: the only store that MCP keys and intake keys work for in public mode.

A public deployment gives visitors private sandboxes and no keys. The owner can additionally run one
showcase store of the fictional shop, in its own database schema (`showcase`), served by separate
services (see `deploy/production/compose.prod.yaml`, profile `showcase`). Keys for it are issued
here, by the owner on the server, never through a public endpoint:

    docker compose exec showcase-api python -B -m decisionops.store.showcase issue-agent-key \\
        --label "Claude Desktop" --investigate

Every command refuses to run unless the database URL's search_path names a schema that starts with
`showcase`, so a key can never be written into the visitor database or any other store.
"""

import argparse
import json
import os
import sys

import sqlalchemy as sa
from sqlalchemy.engine import make_url

from decisionops.store import agent_keys, integrations
from decisionops.store import schema as db
from decisionops.store.delivery_seed import STORE_ID

OWNER = "owner:cli"
SCHEMA_PREFIX = "showcase"


class NotAShowcase(RuntimeError):
    pass


def showcase_schema(url=None):
    """The schema named by the URL's search_path, or raise: this is the guard for every command."""
    if os.environ.get("COMMERCE_PUBLIC_DEMO") == "1":
        raise NotAShowcase("The showcase runs in private mode; COMMERCE_PUBLIC_DEMO must be 0")
    if os.environ.get("COMMERCE_SANDBOX_DATABASE_URL"):
        raise NotAShowcase("The showcase must not have the visitor sandbox database configured")
    url = make_url(url or os.environ.get("COMMERCE_DATABASE_URL", ""))
    options = str(url.query.get("options", ""))
    for part in options.split():
        if part.startswith("-csearch_path="):
            # Exactly one schema. A fallback such as "showcase,public" would let an already
            # migrated public schema hide a missing showcase one and write into the wrong place.
            only = part.split("=", 1)[1].strip()
            if only.startswith(SCHEMA_PREFIX) and only.replace("_", "").isalnum():
                return only
    raise NotAShowcase(
        "COMMERCE_DATABASE_URL must set options=-csearch_path=showcase (exactly one schema, named "
        f"{SCHEMA_PREFIX}*)"
    )


def _engine(url=None):
    from decisionops.store.database import database_engine

    showcase_schema(url)
    return database_engine(url)


def prepare(url=None):
    """Create the schema (idempotent). Uses a connection without the search_path option."""
    from decisionops.store.database import database_engine

    url = url or os.environ.get("COMMERCE_DATABASE_URL", "")
    schema = showcase_schema(url)
    plain = make_url(url).difference_update_query(["options"])
    engine = database_engine(plain)
    try:
        with engine.begin() as c:
            c.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    finally:
        engine.dispose()
    return schema


def seed_if_empty(url=None):
    from decisionops.store.portfolio_seed import seed

    engine = _engine(url)
    try:
        with engine.connect() as c:
            if c.execute(sa.select(sa.func.count()).select_from(db.orders)).scalar_one():
                return {"seeded": False}
        seed(engine)
        return {"seeded": True}
    finally:
        engine.dispose()


def run(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="create the showcase schema")
    commands.add_parser("seed", help="seed the fictional shop if the store is empty")
    issue = commands.add_parser("issue-agent-key", help="a key for an MCP client (shown once)")
    issue.add_argument("--label", required=True)
    issue.add_argument("--investigate", action="store_true", help="enable the investigate scope")
    issue.add_argument("--daily", type=int, default=agent_keys.DAILY_DEFAULT)
    issue.add_argument("--per-minute", type=int, default=agent_keys.PER_MINUTE_DEFAULT)
    intake = commands.add_parser("issue-intake-key", help="a signing key for a helpdesk or carrier")
    intake.add_argument("--label", required=True)
    commands.add_parser("keys", help="list agent keys and intake keys")
    revoke = commands.add_parser(
        "revoke", help="revoke an agent key (KEY-...) or intake key (ik_...)"
    )
    revoke.add_argument("key_id")
    hook = commands.add_parser("settings", help="the webhook URL and auto-investigation switch")
    hook.add_argument("--webhook-url")
    hook.add_argument("--auto-investigate", choices=("on", "off"))
    hook.add_argument("--auto-daily-cap", type=int)
    args = parser.parse_args(argv)

    if args.command == "prepare":
        return {"schema": prepare()}
    if args.command == "seed":
        return seed_if_empty()
    engine = _engine()
    try:
        with engine.begin() as c:
            if args.command == "issue-agent-key":
                return agent_keys.issue(
                    c,
                    STORE_ID,
                    args.label,
                    OWNER,
                    can_investigate=args.investigate,
                    daily_investigations=args.daily,
                    calls_per_minute=args.per_minute,
                )
            if args.command == "issue-intake-key":
                return integrations.issue_intake_key(c, STORE_ID, args.label, OWNER)
            if args.command == "keys":
                return {
                    "agent_keys": agent_keys.listing(c, STORE_ID),
                    "intake_keys": integrations.list_intake_keys(c, STORE_ID),
                }
            if args.command == "revoke":
                if args.key_id.startswith("KEY-"):
                    agent_keys.revoke(c, STORE_ID, args.key_id, OWNER)
                else:
                    integrations.revoke_intake_key(c, STORE_ID, args.key_id, OWNER)
                return {"id": args.key_id, "revoked": True}
            current = integrations.settings(c, STORE_ID)
            if args.webhook_url is not None or args.auto_investigate or args.auto_daily_cap:
                integrations.save_settings(
                    c,
                    STORE_ID,
                    OWNER,
                    webhook_url=args.webhook_url
                    if args.webhook_url is not None
                    else current["webhook_url"],
                    auto_investigate=(args.auto_investigate == "on")
                    if args.auto_investigate
                    else current["auto_investigate"],
                    auto_daily_cap=args.auto_daily_cap or current["auto_daily_cap"],
                )
            return integrations.public_settings(c, STORE_ID)
    finally:
        engine.dispose()


def main(argv=None):  # pragma: no cover - the command line
    try:
        print(json.dumps(run(argv), indent=2, default=str))
    except NotAShowcase as problem:
        print(f"Refused: {problem}", file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":  # pragma: no cover
    main()

"""Inspection and recovery of archived session ledger rows."""

import sqlalchemy as sa
from decisionops.store import schema as db
from decisionops.domain.cases import clock
from decisionops.domain.proposals import document_hash
from decisionops.llm.session_contract import Config


def records(c, run_id):
    saved = [
        dict(r)
        for r in c.execute(
            sa.select(db.adaptive_sessions)
            .where(db.adaptive_sessions.c.run_id == run_id)
            .order_by(db.adaptive_sessions.c.ordinal)
        ).mappings()
    ]
    for r in saved:
        if document_hash(r["config"]) != r["config_hash"]:
            raise ValueError("Session configuration hash mismatch")
        Config(**r["config"])  # Historical syntax only; never consult current pins.
    return saved


def audit(c, sid, kind, data):
    n = (
        c.execute(
            sa.select(
                sa.func.coalesce(sa.func.max(db.adaptive_session_events.c.sequence), 0)
            ).where(db.adaptive_session_events.c.session_id == sid)
        ).scalar_one()
        + 1
    )
    c.execute(
        db.adaptive_session_events.insert().values(
            session_id=sid, sequence=n, kind=kind, data=data, created_at=clock(c)
        )
    )


def recover(c, run):
    for r in records(c, run["id"]):
        if not r["retired"] and r["state"] in ("waiting", "loading", "ready", "uncertain"):
            c.execute(
                db.adaptive_sessions.update()
                .where(db.adaptive_sessions.c.id == r["id"])
                .values(state="uncertain", retired=True)
            )
            audit(
                c,
                r["id"],
                "operator_recovery",
                {"reservation_retained": True, "no_redispatch": True},
            )

"""Short-lived write tokens for platform writes over MCP.

A shop or carrier write tool acts only with a token that DecisionOps signs after its
database shows the human (or approval-policy) steps that authorise the write:

* execute: an approval of the exact proposal (case, generation, proposal id and content
  hash, operation id) and a separate confirmation of that operation, either a person's
  execute request or a policy confirmation whose undo window has ended;
* message: an authenticated person sending this exact text for this case;
* claim: an authenticated person filing this exact claim draft.

The platform server checks the signature and expiry, then re-checks the same facts in
the database before it acts. Models never mint tokens: no model-facing tool calls this.
"""

import base64
import hashlib
import hmac
import json
import os
import time

import sqlalchemy as sa

from decisionops.store import schema as db

TTL_SECONDS = 120
KINDS = ("execute", "message", "claim")


class WriteRefused(ValueError):
    """The write token is missing, invalid, expired or no longer matches the case."""


def secret():
    value = os.environ.get("COMMERCE_PLATFORM_WRITE_SECRET", "")
    if len(value) < 32 or not value.isascii():
        raise WriteRefused("Platform writes are not configured")
    return value.encode()


def _sign(claims, key):
    body = base64.urlsafe_b64encode(json.dumps(claims, sort_keys=True).encode()).decode()
    return body + "." + hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def verify(token, *, kind, key=None, now=None):
    """Check signature, kind and expiry. The caller still re-checks the database."""
    key = key or secret()
    try:
        body, signature = token.split(".")
        expected = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
    except (ValueError, AttributeError, TypeError):
        raise WriteRefused("Write token is malformed") from None
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        raise WriteRefused("Write token signature is invalid")
    try:
        claims = json.loads(base64.urlsafe_b64decode(body.encode()))
    except ValueError:
        raise WriteRefused("Write token is malformed") from None
    if not isinstance(claims, dict):
        raise WriteRefused("Write token is malformed")
    if claims.get("kind") != kind:
        raise WriteRefused("Write token is for another kind of write")
    if (now or time.time()) >= claims.get("exp", 0):
        raise WriteRefused("Write token has expired")
    return claims


def _human(actor):
    if not isinstance(actor, str) or not actor or actor.startswith(("policy:", "model", "system")):
        raise WriteRefused("Only an authenticated person can authorise this write")
    return actor


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def confirmed_execution(connection, store, case_id, operation_id, now=None):
    """The approved exact proposal and its separate confirmation, or WriteRefused."""
    from decisionops.domain.cases import clock

    case = (
        connection.execute(
            sa.select(db.cases)
            .join(db.orders, db.orders.c.id == db.cases.c.order_id)
            .where(db.cases.c.id == case_id, db.orders.c.store_id == store)
        )
        .mappings()
        .one_or_none()
    )
    if case is None or not case["approval_id"]:
        raise WriteRefused("No approved proposal for this case")
    review = (
        connection.execute(
            sa.select(db.reviews).where(
                db.reviews.c.id == case["approval_id"],
                db.reviews.c.decision == "approve",
                db.reviews.c.operation_id == operation_id,
            )
        )
        .mappings()
        .one_or_none()
    )
    if review is None:
        raise WriteRefused("The operation does not match the approved proposal")
    if review["actor"].startswith("policy:"):
        pending = connection.execute(
            sa.select(db.policy_confirmations.c.due_at).where(
                db.policy_confirmations.c.review_id == review["id"],
                db.policy_confirmations.c.status == "pending",
            )
        ).scalar()
        if pending is None or clock(connection, now) < pending:
            raise WriteRefused("The approval policy's undo window has not ended")
        confirmer = review["actor"]
    else:
        job = connection.execute(
            sa.select(db.jobs.c.id).where(
                db.jobs.c.case_id == case_id,
                db.jobs.c.action == "execute",
                db.jobs.c.operation_id == operation_id,
            )
        ).first()
        if job is None:
            raise WriteRefused("Approval alone is not enough: confirm the operation first")
        confirmer = review["actor"]
    from decisionops.domain.investigations import load_proposal

    proposal = load_proposal(connection, review["proposal_id"])
    action = (proposal["document"].get("resolution") or {}).get("action", "replace")
    return {
        "case_id": case_id,
        "generation": review["generation"],
        "proposal_id": review["proposal_id"],
        "content_hash": review["content_hash"],
        "operation_id": operation_id,
        "action": action,
        "actor": confirmer,
    }


def mint_execution(connection, store, case_id, operation_id, *, key=None, now=None):
    binding = confirmed_execution(connection, store, case_id, operation_id, now)
    return _sign(
        {"kind": "execute", "store": store, "exp": int(time.time()) + TTL_SECONDS, **binding},
        key or secret(),
    )


def mint_message(store, case_id, text, request_id, actor, *, key=None):
    return _sign(
        {
            "kind": "message",
            "store": store,
            "case_id": case_id,
            "text_sha256": text_hash(text),
            "request_id": request_id,
            "actor": _human(actor),
            "exp": int(time.time()) + TTL_SECONDS,
        },
        key or secret(),
    )


def mint_claim(store, case_id, content_hash, actor, *, key=None):
    return _sign(
        {
            "kind": "claim",
            "store": store,
            "case_id": case_id,
            "content_hash": content_hash,
            "actor": _human(actor),
            "exp": int(time.time()) + TTL_SECONDS,
        },
        key or secret(),
    )

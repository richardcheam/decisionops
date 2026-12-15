"""One-time approval links: signed, bound to store, case, proposal id and content hash.

Opening a link changes nothing. Approving through it needs an authenticated approver and a
POST that repeats the link token (its CSRF token). A changed or stale proposal, an expired,
used or foreign link is refused. Approval stays separate from the confirmation step.
"""

import base64
import hashlib
import hmac
import os
import secrets
from datetime import timedelta

import sqlalchemy as sa

from decisionops.domain.cases import clock
from decisionops.store import schema as db

TTL = timedelta(minutes=15)


class LinkRefused(ValueError):
    """Why the link cannot be used. `reason` is stable for tests and the page."""

    def __init__(self, reason, message=None):
        super().__init__(message or reason)
        self.reason = reason


def _key():
    value = os.environ.get("COMMERCE_APPROVAL_LINK_SECRET", "")
    if len(value) < 32 or not value.isascii():
        raise LinkRefused("not_configured", "Approval links are not configured")
    return value.encode()


def _bound(row):
    return "|".join(
        str(part)
        for part in (
            row["id"],
            row["store_id"],
            row["case_id"],
            row["kind"],
            row["generation"],
            row["proposal_id"],
            row["content_hash"],
            int(row["expires_at"].timestamp()),
        )
    )


def _sign(row):
    return hmac.new(_key(), _bound(row).encode(), hashlib.sha256).digest()


def mint(c, store, case_id, kind, content_hash, *, generation=None, proposal_id=None, by, now=None):
    moment = clock(c, now)
    row = {
        "id": secrets.token_hex(16),
        "store_id": store,
        "case_id": case_id,
        "kind": kind,
        "generation": generation,
        "proposal_id": proposal_id,
        "content_hash": content_hash,
        "created_by": by,
        "created_at": moment,
        "expires_at": (moment + TTL).replace(microsecond=0),
    }
    c.execute(db.approval_links.insert().values(**row))
    return row["id"] + "." + base64.urlsafe_b64encode(_sign(row)).decode().rstrip("=")


def resolve(c, token, store, now=None):
    """The link row, checked for signature, store, expiry and use. Not for staleness."""
    try:
        link_id, signature = token.split(".")
    except (ValueError, AttributeError):
        raise LinkRefused("malformed") from None
    row = (
        c.execute(sa.select(db.approval_links).where(db.approval_links.c.id == link_id))
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise LinkRefused("unknown")
    expected = base64.urlsafe_b64encode(_sign(row)).decode().rstrip("=")
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        raise LinkRefused("signature")
    if row["store_id"] != store:
        raise LinkRefused("other_store")
    if row["used_at"] is not None:
        raise LinkRefused("used")
    if clock(c, now) >= row["expires_at"]:
        raise LinkRefused("expired")
    return row


def check_current(c, row):
    """The proposal this link was made for must still be the case's current one."""
    from decisionops.domain.cases import show_case

    case = show_case(c, row["case_id"])
    proposal = case.get("proposal")
    if (
        row["kind"] != "proposal"
        or not proposal
        or proposal["id"] != row["proposal_id"]
        or proposal["content_hash"] != row["content_hash"]
        or case["generation"] != row["generation"]
        or case["status"] in ("executed", "rejected", "escalated")
        or case.get("approval")
    ):
        raise LinkRefused("stale", "This proposal changed or was already decided")
    return case


def check_confirmable(c, row):
    """The approved proposal this confirmation link was minted for, still waiting to be created.

    Returns the case and the approved operation ID. A confirmation link only exists after a person
    approved through a proposal link; it can neither approve nor be used for anything else.
    """
    from decisionops.domain.cases import show_case

    case = show_case(c, row["case_id"])
    proposal, approval = case.get("proposal"), case.get("approval")
    if (
        row["kind"] != "confirm"
        or not proposal
        or not approval
        or not approval.get("operation_id")
        or proposal["id"] != row["proposal_id"]
        or proposal["content_hash"] != row["content_hash"]
        or case["generation"] != row["generation"]
        or case["status"] in ("executed", "rejected", "escalated")
    ):
        raise LinkRefused("stale", "This proposal changed or was already created")
    return case, approval["operation_id"]


def consume(c, row, by, now=None):
    done = c.execute(
        db.approval_links.update()
        .where(db.approval_links.c.id == row["id"], db.approval_links.c.used_at.is_(None))
        .values(used_at=clock(c, now), used_by=by)
    )
    if done.rowcount != 1:
        raise LinkRefused("used")

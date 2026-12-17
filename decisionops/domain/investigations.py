"""Durable investigations; callers own transactions. Business records are read only."""

import json
import uuid

import sqlalchemy as sa

from decisionops.store import schema as db
from decisionops.domain.proposals import (
    build_proposal,
    build_resolution_proposal,
    check_proposal,
    document_hash,
)
from decisionops.domain.resolution_evidence import ITEM_CLAIMS, resolution_eligibility
from decisionops.domain.read_tools import AssessmentRequest, canonical, read_assessment


def investigate(connection, request, now, *, resolution_action=None, case_id=None):
    assessment = json.loads(canonical(read_assessment(connection, request, now)))
    investigation_id = "INV-" + uuid.uuid4().hex
    connection.execute(
        sa.insert(db.investigations).values(
            id=investigation_id, order_id=request.order_id, created_at=now, assessment=assessment
        )
    )
    if resolution_action is None:
        # The unnamed proposal is a missing-parcel replacement. It is not built for a damaged, wrong-item or
        # missing-item claim: those need a confirmed delivery and a person's check, and get options only then.
        eligibility = resolution_eligibility(connection, request, assessment, now, case_id=case_id)
        item_claim = eligibility is not None and eligibility["claim_type"] in ITEM_CLAIMS
        document = None if item_claim else build_proposal(assessment)
    else:
        eligibility = resolution_eligibility(connection, request, assessment, now, case_id=case_id)
        document = build_resolution_proposal(assessment, eligibility, resolution_action)
        if document is None:
            raise ValueError("Selected resolution is not permitted by current evidence")
    proposal_id = None
    if document is not None:
        proposal_id = "PROP-" + uuid.uuid4().hex
        connection.execute(
            sa.insert(db.proposals).values(
                id=proposal_id,
                investigation_id=investigation_id,
                created_at=now,
                document=document,
                content_hash=document_hash(document),
            )
        )
    return {
        "investigation_id": investigation_id,
        "proposal_id": proposal_id,
        "created_at": now.isoformat(),
        "decision": assessment["decision"],
        "scope_reasons": assessment["scope_reasons"],
        "execution_authorized": False,
    }


def load_proposal(connection, proposal_id):
    row = (
        connection.execute(sa.select(db.proposals).where(db.proposals.c.id == proposal_id))
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ValueError("Proposal not found")
    result = dict(row)
    if document_hash(result["document"]) != result["content_hash"]:
        raise ValueError("Stored proposal content hash mismatch; investigate audit integrity")
    return result


def inspect_investigation(connection, investigation_id):
    row = (
        connection.execute(
            sa.select(db.investigations).where(db.investigations.c.id == investigation_id)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ValueError("Investigation not found")
    result = dict(row)
    proposal_id = connection.execute(
        sa.select(db.proposals.c.id).where(db.proposals.c.investigation_id == investigation_id)
    ).scalar_one_or_none()
    result["proposal"] = load_proposal(connection, proposal_id) if proposal_id else None
    return result


def recheck(connection, proposal_id, now):
    saved = load_proposal(connection, proposal_id)
    request = AssessmentRequest(**saved["document"]["request"])
    current = read_assessment(connection, request, now)
    eligibility = (
        resolution_eligibility(
            connection, request, current, now, case_id=saved["document"].get("case_id")
        )
        if saved["document"].get("schema_version") == 2
        else None
    )
    result = check_proposal(saved["document"], current, eligibility=eligibility)
    result.update(
        proposal_id=proposal_id,
        investigation_id=saved["investigation_id"],
        checked_at=now.isoformat(),
        current_assessment=current,
    )
    return result

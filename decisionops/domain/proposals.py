"""Pure proposal contents and review checks; neither approval nor execution."""

from copy import deepcopy
import hashlib
import json

from decisionops.domain.eligibility import REQUIREMENTS
from decisionops.domain.policy_binding import policy_binding
from decisionops.domain.resolution_policy import POLICY_VERSION, assess_options


def document_hash(document):
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def binding(assessment, action="propose_replacement"):
    versions = {tool["requirement"]: tool["source_version"] for tool in assessment["read_tools"]}
    if set(versions) != set(REQUIREMENTS):
        raise ValueError("Assessment must contain every evidence version")
    bound_policy = policy_binding(assessment, action)
    return {
        "schema_version": 1,
        "action": "propose_replacement",
        "request": deepcopy(assessment["request"]),
        "policy_id": assessment["policy_id"],
        "source_versions": versions,
        **({"policy_binding": bound_policy} if bound_policy else {}),
    }


def build_proposal(assessment):
    if assessment["decision"]["status"] != "eligible_to_propose" or assessment["scope_reasons"]:
        return None
    return binding(assessment)


def permitted_resolutions(assessment, eligibility):
    if eligibility is None or not eligibility.get("evidence_versions"):
        return {"allowed": [], "excluded": {"case": ["evidence_unavailable"]}}
    scoped = assess_options(
        eligibility["claim_type"],
        eligibility["facts"],
        quantity=eligibility["quantity"],
        item_value_minor=eligibility["item_value_minor"],
        currency=eligibility["currency"],
    )
    scope_reasons = set(assessment["scope_reasons"])
    if eligibility["claim_type"] in {"damaged", "wrong_item", "missing_item"}:
        scope_reasons.discard("partial_request")
    if scope_reasons:
        return {"allowed": [], "excluded": {"case": sorted(scope_reasons), **scoped["excluded"]}}
    return scoped


def build_resolution_proposal(assessment, eligibility, action):
    """Build a proposal for a deterministic option using server-derived eligibility."""
    scoped = permitted_resolutions(assessment, eligibility)
    selected = next((option for option in scoped["allowed"] if option["action"] == action), None)
    if selected is None:
        return None
    return {
        **binding(assessment, action),
        "schema_version": 2,
        "action": action,
        "resolution_policy": POLICY_VERSION,
        "claim_type": eligibility["claim_type"],
        "case_id": eligibility.get("case_id"),
        "resolution": selected,
        "resolution_evidence_versions": deepcopy(eligibility["evidence_versions"]),
    }


def check_proposal(document, current, *, eligibility=None):
    current_binding = binding(current)
    if document.get("schema_version") == 2:
        latest = build_resolution_proposal(current, eligibility, document["action"])
    else:
        latest = current_binding
    changed = [
        name
        for name in REQUIREMENTS
        # A proposal signed before a condition existed has no version for it: it is stale.
        if document["source_versions"].get(name) != current_binding["source_versions"][name]
    ]
    if latest is not None and "policy_binding" not in document:
        # Previously signed documents already bind the complete source versions.
        # Compare their original shape without changing their saved hash.
        latest.pop("policy_binding", None)
    matches = document == latest
    eligible = latest is not None and (
        document.get("schema_version") == 2
        or (current["decision"]["status"] == "eligible_to_propose" and not current["scope_reasons"])
    )
    return {
        "status": "valid_for_review" if matches and eligible else "requires_reinvestigation",
        "binding_matches": matches,
        "changed_requirements": changed,
        "current_decision": deepcopy(current["decision"]),
        "scope_reasons": list(current["scope_reasons"]),
        "execution_authorized": False,
    }

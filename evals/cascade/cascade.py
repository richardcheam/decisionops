"""Measure eligibility-scoped cascade rankings with resumable Bedrock calls."""

import argparse
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import time

from decisionops.domain.proposals import build_resolution_proposal, permitted_resolutions
from decisionops.domain.resolution_cascade import boundary_review, choose, summarize
from decisionops.domain.resolution_evidence import resolution_eligibility
from decisionops.llm.bedrock import BedrockEvidenceModel
from decisionops.llm.spend import RunSpend, SpendLimit, model_catalog
from evals.database import isolated_schema
from evals.fixtures import ANCHOR, populate
from evals.resolution.run import ROOT, Usage, assessment_for, bounded_sample, load_split, reason_for

PROTOCOL = "m7-scoped-rank-v1"
SCHEMA = {
    "type": "object",
    "required": ["action"],
    "additionalProperties": False,
    "properties": {"action": {"type": "string"}},
}


def measure(
    connection, row, models, spend, catalog, key, *, local=None, selective=None, challenge=False
):
    case_id, request = populate(connection, row["setup"])
    assessment = assessment_for(connection, request, ANCHOR, row["setup"]["policy"] == "missing")
    evidence = resolution_eligibility(connection, request, assessment, ANCHOR, case_id=case_id)
    scope = row["setup"]["claim"]
    policy = assessment["facts"]["policy_permits"]
    permitted = (
        permitted_resolutions(assessment, evidence)
        if evidence and evidence["claim_type"] == scope and policy is True
        else {"allowed": [], "excluded": {}}
    )
    options = permitted["allowed"]
    actions = tuple(
        option["action"]
        for option in options
        if build_resolution_proposal(assessment, evidence, option["action"]) is not None
    )
    reason = "proposal_ready" if actions else reason_for(connection, request, assessment, evidence)
    if (
        challenge
        and not actions
        and reason == "no_eligible_resolution"
        and any("value_outside_policy" in reasons for reasons in permitted["excluded"].values())
    ):
        reason = "value_outside_policy"
    if not actions and reason == "no_eligible_resolution":
        reason = {
            "not_received": "loss_unconfirmed",
            "very_late": "in_transit_unconfirmed",
        }.get(
            scope,
            "item_issue_unverified"
            if not row["setup"]["staff_verified"]
            else "delivery_unconfirmed",
        )
    trusted = {
        "actions": actions,
        "state": "ready"
        if actions
        else "blocked"
        if reason in {"payment_not_paid", "already_compensated", "policy_refused"}
        else "review",
        "reason": reason,
    }
    at_boundary = challenge and bool(evidence) and boundary_review(evidence["item_value_minor"])
    calls = {}
    if len(actions) > 1:
        schema = {**SCHEMA, "properties": {"action": {"type": "string", "enum": list(actions)}}}
        instruction = (
            "Rank eligible outcomes for a retail support agent. Prefer fulfilling the original "
            "purchase without charging again. For a late parcel still in transit, prefer "
            "waiting and checking again. Choose only one supplied action."
        )
        evidence_input = {"claim": scope, "options": options}
        for role, name in models.items():
            if role == "large" and selective:
                small, threshold = selective["small"], selective["threshold"]
                _, should_escalate = choose(calls[small]["vote"], None, actions, threshold)
                if not should_escalate and not at_boundary:
                    continue
            samples = 1 if role in {"large", "local"} else 3
            results = []
            for index in range(samples):
                started = time.monotonic()
                adapter = None
                usage = Usage()
                error = None
                action = None
                try:
                    if role == "local":
                        candidate = local.extract_json(
                            instruction,
                            evidence_input,
                            schema,
                            timeout=4,
                            config={"callbacks": [usage]},
                        )
                    else:
                        adapter = BedrockEvidenceModel(
                            name,
                            catalog,
                            spend,
                            f"{key}:{role}:{index}",
                            capture_raw=True,
                            temperature=0 if role == "large" else 0.35,
                        )
                        candidate = adapter.extract_json(instruction, evidence_input, schema)
                    if set(candidate) != {"action"} or candidate["action"] not in actions:
                        raise ValueError("Invalid option")
                    action = candidate["action"]
                except SpendLimit as failure:
                    if "already has a reservation" not in str(failure):
                        raise
                    error = "InterruptedCall"
                except Exception as failure:
                    error = type(failure).__name__
                results.append(
                    {
                        "action": action,
                        "error": error,
                        "model": name,
                        "usage": adapter.latest_usage if adapter else usage.tokens or None,
                        "cost_nanos": sum((adapter.latest_cost or {}).values()) if adapter else 0,
                        "raw_text": adapter.raw_text if adapter else None,
                        "elapsed_ms": round((time.monotonic() - started) * 1000),
                    }
                )
            calls[role] = {
                "samples": results,
                "vote": summarize([sample["action"] for sample in results], actions),
            }
    record = {"id": row["id"], "expected": row["expected"], "trusted": trusted, "calls": calls}
    if selective:
        small = calls.get(selective["small"], {}).get("vote", (None, 0.0))
        large = calls.get("large", {}).get("vote", (None, 0.0))[0]
        action, escalated = choose(
            (None, 0.0) if at_boundary else small, large, actions, selective["threshold"]
        )
        record["decision"] = {"action": action, "confidence": small[1], "escalated": escalated}
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "heldout"), required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cap", default="3")
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--cascade-only", action="store_true")
    parser.add_argument("--challenge", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    catalog = model_catalog(ROOT / "config/model_costs.toml")
    selection = catalog["selection"]
    if args.split == "heldout" and not args.selection:
        parser.error("Provide the frozen development selection for held-out execution")
    if args.cascade_only and args.split != "heldout":
        parser.error("Selective dispatch requires an already frozen configuration")
    if args.split == "dev" and args.selection:
        parser.error("Development compares the configured small-model candidates")
    plan = json.loads(args.selection.read_text()) if args.selection else None
    small = [plan["small"]] if plan else selection["cascade_small_candidates"]
    models = {**{name: name for name in small}, "large": selection["large"]}
    local = None
    if args.split == "heldout" and not args.cascade_only:
        from decisionops.llm.model import ChatModel

        local = ChatModel.from_environment(provider="ollama")
        models["local"] = local.model
    spend = RunSpend(args.out.with_suffix(".sqlite"), args.cap)
    if args.challenge:
        if not args.cascade_only:
            parser.error("Use --cascade-only for measured challenge escalation")
        from evals.cascade.cascade_challenge import load

        rows, digest = load()
    else:
        rows, digest = load_split(args.split)
    rows = bounded_sample(rows, args.limit)
    protocol = sha256(
        json.dumps(
            {
                "method": PROTOCOL,
                "data": digest,
                "ids": [row["id"] for row in rows],
                "models": models,
                "selection": plan,
                "split": args.split,
                **({"mode": "selective"} if args.cascade_only else {}),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    print(f"{len(rows)} cases planned. Trace export off. Hard run cap ${args.cap}.", flush=True)
    with args.out.open("a+" if args.resume else "x+", encoding="utf-8") as output:
        fcntl.flock(output, fcntl.LOCK_EX | fcntl.LOCK_NB)
        output.seek(0)
        existing = [json.loads(line) for line in output]
        keys = {item["id"] for item in existing}
        if len(keys) != len(existing) or any(row["protocol"] != protocol for row in existing):
            raise ValueError("Cannot resume a different cascade protocol")
        with isolated_schema(os.environ.get("COMMERCE_TEST_DATABASE_URL")) as engine:
            for row in rows:
                if row["id"] in keys:
                    continue
                with engine.connect() as connection:
                    evidence = measure(
                        connection,
                        row,
                        models,
                        spend,
                        catalog,
                        f"{protocol}:{row['id']}",
                        local=local,
                        selective=plan if args.cascade_only else None,
                        challenge=args.challenge,
                    )
                output.write(json.dumps({**evidence, "protocol": protocol}) + "\n")
                output.flush()
                os.fsync(output.fileno())
                print(row["id"], evidence["trusted"]["reason"], len(evidence["calls"]), flush=True)


if __name__ == "__main__":
    main()

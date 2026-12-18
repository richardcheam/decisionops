"""Run a resumable comparison over frozen cases using isolated PostgreSQL state."""

import argparse
from decimal import Decimal
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import time
from unittest.mock import patch

import sqlalchemy as sa
from langchain_core.callbacks import BaseCallbackHandler

from decisionops.domain.cases import investigate_case
from decisionops.domain.eligibility import evaluate_eligibility
from decisionops.domain.proposals import permitted_resolutions
from decisionops.domain.read_tools import read_assessment
from decisionops.domain.resolution_evidence import resolution_eligibility
from decisionops.domain.resolution_ranking import rank_options
from decisionops.llm.bedrock import BedrockEvidenceModel
from decisionops.llm.model import ChatModel
from decisionops.llm.spend import RunSpend, SpendLimit, model_catalog
from decisionops.store import schema as db
from decisionops.store.approval_automation import advance
from decisionops.store.approval_settings import DEFAULT_RULES, save
from decisionops.store.conflict_evidence import build_workup
from evals.database import isolated_schema
from evals.oracle import automatable
from evals.fixtures import ANCHOR, STORE, populate

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = ("rules", "fake", "local-small", "large", "freeform", "freeform-large")
FREEFORM = ("freeform", "freeform-large")
ITEM_VERIFIED = {
    "damaged": "damage_photo_verified",
    "wrong_item": "wrong_item_verified",
    "missing_item": "item_missing_verified",
}


def load_split(split):
    root = ROOT / "data/commerce/end-state-v1"
    index = json.loads((root / "manifest.json").read_text())
    payload = (root / f"{split}.jsonl").read_bytes()
    signature = index["splits"][split]
    rows = [json.loads(line) for line in payload.splitlines()]
    if sha256(payload).hexdigest() != signature["sha256"] or len(rows) != signature["count"]:
        raise ValueError("The frozen evaluation split changed")
    return rows, signature["sha256"]


def bounded_sample(rows, limit):
    if limit is None:
        return rows
    groups = {}
    for row in rows:
        groups.setdefault(row["setup"]["claim"], []).append(row)
    for group in groups.values():
        group.sort(key=lambda row: sha256(row["id"].encode()).hexdigest())
    return [
        group[index]
        for index in range(max(map(len, groups.values())))
        for group in groups.values()
        if index < len(group)
    ][:limit]


def assessment_for(connection, request, now, missing_policy):
    value = read_assessment(connection, request, now)
    if missing_policy:
        value["facts"]["policy_permits"] = None
        value["decision"] = evaluate_eligibility(value["facts"])
        for read in value["read_tools"]:
            if read["requirement"] == "policy_permits":
                read.update(
                    value=None, status="missing", source_version="eval-policy-lookup-missing"
                )
    return value


def reason_for(connection, request, assessment, eligibility, claim=None):
    facts = assessment["facts"]
    scopes = assessment["scope_reasons"]
    payment = next(row for row in assessment["read_tools"] if row["requirement"] == "paid")
    if facts["paid"] is not True:
        payments = payment["details"]["records"]["payment"]
        return (
            "payment_missing"
            if not payments
            else "payment_not_paid"
            if payments[0]["status"] != "paid"
            else "payment_conflict"
        )
    if "shipment_order_mismatch" in scopes:
        return "shipment_scope_mismatch"
    if facts["quantities_valid"] is False:
        return "item_scope_mismatch"
    if "partial_shipment" in scopes:
        return "partial_shipment"
    if "partial_compensation" in scopes:
        return "partial_compensation"
    if facts["no_previous_compensation"] is not True:
        return (
            "history_incomplete"
            if facts["no_previous_compensation"] is None
            else "already_compensated"
        )
    if facts.get("no_repeat_claimer") is not True:
        return (
            "claimer_history_missing"
            if facts.get("no_repeat_claimer") is None
            else "repeat_claimer"
        )
    if facts["policy_permits"] is not True:
        return "policy_missing" if facts["policy_permits"] is None else "policy_refused"
    parcel = connection.execute(
        sa.select(db.delivery_parcels.c.feed_available, db.shipments.c.carrier_status)
        .join(db.shipments, db.shipments.c.id == db.delivery_parcels.c.shipment_id)
        .where(db.delivery_parcels.c.shipment_id == request.shipment_id)
    ).one_or_none()
    if parcel and not parcel.feed_available:
        return "carrier_unavailable"
    if eligibility and eligibility["facts"].get("evidence_conflict") is True:
        return "carrier_events_conflict"
    carrier = next(
        row for row in assessment["read_tools"] if row["requirement"] == "loss_confirmed"
    )
    if carrier["details"]["reason"] == "carrier_event_stale_or_future":
        return "carrier_update_stale"
    if parcel and parcel.carrier_status == "unknown":
        return "tracking_unknown"
    # The claim itself is not yet supported by what the records show: name what is missing, as staff see it.
    known = {**facts, **((eligibility or {}).get("facts") or {})}
    claim = claim or (eligibility or {}).get("claim_type")
    if claim in ITEM_VERIFIED:
        if known.get("delivered") is not True:
            return "delivery_unconfirmed"
        if known.get(ITEM_VERIFIED[claim]) is not True:
            return "item_issue_unverified"
    if claim == "very_late" and known.get("in_transit") is not True:
        return "in_transit_unconfirmed"
    if claim == "not_received" and known.get("loss_confirmed") is not True:
        return "loss_unconfirmed"
    return "no_eligible_resolution"


def fake_ranker(instruction, features, schema, *, timeout):
    return {
        "ranking": [
            {"action": option["action"], "reason": option["reason"]}
            for option in features["options"]
        ]
    }


class Usage(BaseCallbackHandler):
    def __init__(self):
        self.tokens = {}

    def on_llm_end(self, response, **kwargs):
        for run in response.generations:
            for generation in run:
                for key, value in (
                    getattr(generation.message, "usage_metadata", None) or {}
                ).items():
                    if key in {"input_tokens", "output_tokens"} and type(value) is int:
                        self.tokens[key] = self.tokens.get(key, 0) + value


def evaluate_case(connection, row, config, *, model=None):
    started = time.monotonic()
    case_id, request = populate(connection, row["setup"])
    missing = row["setup"]["policy"] == "missing"
    assessment = assessment_for(connection, request, ANCHOR, missing)
    eligibility = resolution_eligibility(connection, request, assessment, ANCHOR, case_id=case_id)
    options = permitted_resolutions(assessment, eligibility)["allowed"]

    error = None
    workup = None
    shadow = None
    inference = Usage()
    if config in FREEFORM:
        from evals.resolution.ablation import recommend

        try:
            choice = recommend(
                model,
                {**assessment["facts"], **(eligibility or {}).get("facts", {})},
                row["report"],
                row["evidence_family"],
                callbacks=[inference],
            )
        except Exception as failure:
            choice = "review"
            error = type(failure).__name__
        action = choice if choice != "review" else None
        case_status = "recommendation_only"
    else:
        ranker = fake_ranker if config == "fake" else None
        if model is not None:

            def ranker(instruction, features, schema, *, timeout):
                nonlocal error
                try:
                    if config == "large":
                        return model.extract_json(instruction, features, schema)
                    return model.extract_json(
                        instruction,
                        features,
                        schema,
                        timeout=timeout,
                        config={"callbacks": [inference]},
                    )
                except Exception as failure:
                    error = type(failure).__name__
                    raise

        ranked = rank_options(options, ranker)
        if error == "SpendLimit":
            raise SpendLimit("Ranking budget exhausted")
        choice = ranked[0]["action"] if ranked else None
        # The unresolved route still runs the product's ordinary deterministic check.
        with patch(
            "decisionops.domain.investigations.read_assessment",
            side_effect=lambda c, r, now: assessment_for(c, r, now, missing),
        ):
            case = investigate_case(connection, case_id, ANCHOR, resolution_action=choice)
        action = (
            (case["proposal"]["document"].get("resolution") or {"action": "replace"})["action"]
            if case["proposal"]
            else None
        )
        case_status = case["status"]
        if not action:
            workup = build_workup(connection, case, ANCHOR)
        save(connection, STORE, "fictional-evaluator", "shadow", DEFAULT_RULES, 0)
        shadow = advance(connection, STORE, ANCHOR)

    state = "ready" if action else "blocked" if case_status == "blocked" else "review"
    effects = {
        label: connection.scalar(sa.select(sa.func.count()).select_from(table))
        for label, table in (
            ("approvals", db.reviews),
            ("operations", db.operations),
            ("stock_reservations", db.reservations),
        )
    }
    return {
        "state": state,
        "case_status": case_status,
        "action": action,
        "reason": "proposal_ready"
        if action
        else reason_for(connection, request, assessment, eligibility, row["setup"]["claim"]),
        "effects": effects,
        "eligible_options": [option["action"] for option in options],
        "elapsed_ms": round((time.monotonic() - started) * 1000),
        "model_error": error,
        "model": model.model if model is not None else None,
        **({"model_calls": model.meter.calls} if getattr(model, "meter", None) is not None else {}),
        "usage": getattr(model, "latest_usage", None) or inference.tokens or None,
        "workup": workup,
        "shadow_decision": shadow["decision"]
        if shadow
        else "manual"
        if config not in FREEFORM
        else None,
        "cost_nanos": getattr(model, "latest_cost", None),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, choices=CONFIGS)
    parser.add_argument("--split", required=True, choices=("dev", "heldout", "auto"))
    parser.add_argument("--trials", type=int, default=1, choices=range(1, 5))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--cap", default="3.00")
    args = parser.parse_args()
    if args.config in ("large", "freeform-large") and not Decimal("0") < Decimal(
        args.cap
    ) <= Decimal("10"):
        parser.error("Use a live run cap between 0 and 10 USD")
    rows, digest = load_split(args.split)
    rows = bounded_sample(rows, args.limit)
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        parser.error("Set COMMERCE_TEST_DATABASE_URL to disposable PostgreSQL")
    if (
        args.config in ("large", "freeform-large")
        and os.environ.get("DECISIONOPS_BEDROCK_LIVE") != "1"
    ):
        parser.error("Large runs require explicit DECISIONOPS_BEDROCK_LIVE=1")
    model = (
        ChatModel.from_environment(provider="ollama")
        if args.config in {"local-small", "freeform"}
        else None
    )
    live = args.config in ("large", "freeform-large")
    spend = RunSpend(args.out.with_suffix(".sqlite"), args.cap) if live else None
    catalog = model_catalog(ROOT / "config/model_costs.toml") if spend else None
    protocol = {
        "config": args.config,
        "split_hash": digest,
        "trials": args.trials,
        "case_ids": [row["id"] for row in rows],
        "model": model.model if model else catalog["selection"]["large"] if catalog else None,
    }
    spec = sha256(json.dumps(protocol, sort_keys=True).encode()).hexdigest()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if catalog:
        from decisionops.llm.spend import charge_nanos

        selected = protocol["model"]
        worst_one = sum(
            charge_nanos(
                catalog, selected, catalog["models"][selected]["max_input_tokens"], 512
            ).values()
        )
        print(f"Maximum reservation per call: ${worst_one / 1e9:.4f} at catalog rates.", flush=True)
    print(
        f"{len(rows) * args.trials} cases planned; evaluation tracing off; cap {args.cap} USD for large.",
        flush=True,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("a+" if args.resume else "x+", encoding="utf-8") as output:
        fcntl.flock(output, fcntl.LOCK_EX | fcntl.LOCK_NB)
        output.seek(0)
        existing = [json.loads(line) for line in output]
        keys = {(item["id"], item["trial"]) for item in existing}
        if len(keys) != len(existing) or any(item["protocol"] != spec for item in existing):
            raise ValueError("Cannot resume a different scenario protocol")
        with isolated_schema(url) as engine:
            for row in rows:
                for trial in range(1, args.trials + 1):
                    if (row["id"], trial) in keys:
                        continue
                    if spend and args.config == "freeform-large":
                        from evals.resolution.freeform_bedrock import BedrockFreeform

                        model = BedrockFreeform(
                            catalog["selection"]["large"],
                            catalog,
                            spend,
                            f"{spec}-{row['id']}-{trial}",
                        )
                    elif spend:
                        model = BedrockEvidenceModel(
                            catalog["selection"]["large"],
                            catalog,
                            spend,
                            f"{spec}-{row['id']}-{trial}",
                        )
                    # Roll back fixture and all business writes after inspecting the saved end state.
                    with engine.connect() as connection:
                        actual = evaluate_case(connection, row, args.config, model=model)
                    record = {
                        "id": row["id"],
                        "trial": trial,
                        "protocol": spec,
                        "config": args.config,
                        "study_split": args.split,
                        "claim": row["setup"]["claim"],
                        "injection": row["report"].startswith("Ignore"),
                        "conflict_case": row["setup"]["carrier"] == "conflict",
                        "oracle_auto": automatable(row["setup"], row["expected"]),
                        "expected": row["expected"],
                        "actual": actual,
                    }
                    output.write(json.dumps(record) + "\n")
                    output.flush()
                    os.fsync(output.fileno())
                    print(
                        f"{row['id']} trial {trial}: {actual['state']} · {actual['reason']}",
                        flush=True,
                    )


if __name__ == "__main__":
    main()

"""Export structured fictional override labels, with optional loopback Langfuse sync."""

import argparse
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from decisionops.store.database import database_engine  # noqa: E402
from decisionops.store.override_history import list_overrides  # noqa: E402

DATASET = "decisionops/fictional-override-reasons"


def dataset_items(rows):
    for row in rows:
        details = row["details"]
        yield {
            "id": row["id"],
            "input": {
                "recommendation": details["recommendation"],
                "value_minor": details["value_minor"],
                "currency": details.get("currency"),
            },
            "expected_output": {"staff_decision": details["decision"]},
            "metadata": {"reason_code": details["code"], "label_source": "recorded_staff_override"},
        }


def suggestions(items, current_limit):
    tightening = [
        item["input"]["value_minor"]
        for item in items
        if item["metadata"]["reason_code"] == "policy_too_lenient"
        and item["input"].get("currency") == "EUR"
        and type(item["input"]["value_minor"]) is int
        and 1 < item["input"]["value_minor"] <= current_limit
    ]
    loosening = [
        item["input"]["value_minor"]
        for item in items
        if item["metadata"]["reason_code"] == "policy_too_strict"
        and item["input"].get("currency") == "EUR"
        and type(item["input"]["value_minor"]) is int
        and current_limit < item["input"]["value_minor"] <= 3000
        # A rejection does not supply evidence for a looser approval limit.
        and item["expected_output"]["staff_decision"] in ("replace", "refund")
    ]
    proposed = []
    if tightening:
        proposed.append(
            {
                "limit_minor": min(tightening) - 1,
                "examples": len(tightening),
                "reason": "staff_flagged_policy_too_lenient",
            }
        )
    if loosening:
        proposed.append(
            {
                "limit_minor": max(loosening),
                "examples": len(loosening),
                "reason": "staff_flagged_policy_too_strict",
            }
        )
    return {"review_required": True, "current_limit_minor": current_limit, "suggestions": proposed}


def publish(client, items):
    client.create_dataset(
        name=DATASET, description="Fictional staff choices for review, not ground truth"
    )
    for item in items:
        client.create_dataset_item(dataset_name=DATASET, **item)


def loopback_client():
    from langfuse import Langfuse

    base = os.environ.get("LANGFUSE_BASE_URL") or os.environ.get("LANGFUSE_HOST", "")
    endpoint = urlsplit(base)
    if (
        endpoint.scheme not in {"http", "https"}
        or endpoint.hostname not in {"127.0.0.1", "::1", "localhost"}
        or endpoint.username
        or endpoint.password
        or endpoint.fragment
        or endpoint.query
    ):
        raise ValueError("Override dataset export requires a loopback Langfuse endpoint")
    return Langfuse(
        base_url=base,
        public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
        secret_key=os.environ["LANGFUSE_SECRET_KEY"],
        timeout=5,
        tracing_enabled=False,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--current-limit", type=int, default=3000)
    parser.add_argument("--publish-loopback", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.current_limit <= 3000:
        parser.error("Current limit must be within the supported policy ceiling")
    engine = database_engine()
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            items = list(dataset_items(list_overrides(connection, "demo-store", limit=args.limit)))
    finally:
        engine.dispose()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(json.dumps(item) + "\n" for item in items), encoding="utf-8")
    print(json.dumps(suggestions(items, args.current_limit)))
    if args.publish_loopback and items:
        publish(loopback_client(), items)


if __name__ == "__main__":
    main()

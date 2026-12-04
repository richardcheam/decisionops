"""Bind verified deterministic policy records to exact proposal documents."""

# These clauses describe this exact policy row. Unfamiliar policy versions
# retain their version binding and get no guessed citation.
DEMO_POLICY = {
    "id": "demo-fr-policy-v1",
    "store_id": "demo-store",
    "version": 100,
    "allow_confirmed_loss": True,
    "max_units": 10,
    "carrier_max_age_seconds": 86400,
}


def replacement_clause_id(section):
    return f"demo-store.en.v100.replacement.{section}"


def policy_binding(assessment, action):
    check = next(
        (row for row in assessment["read_tools"] if row["requirement"] == "policy_permits"),
        {},
    )
    records = check.get("details", {}).get("records")
    if not isinstance(records, list) or len(records) != 1:
        return None
    record = records[0]
    if record.get("id") != assessment["policy_id"] or type(record.get("version")) is not int:
        return None
    cites_replacement = (
        action == "propose_replacement"
        or action == "replace"
        and assessment.get("facts", {}).get("loss_confirmed") is True
    )
    clauses = (
        [replacement_clause_id(section) for section in ("3.1", "3.2")]
        if cites_replacement and all(record.get(key) == value for key, value in DEMO_POLICY.items())
        else []
    )
    return {"version": record["version"], "clause_ids": clauses}

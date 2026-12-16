"""Store-scoped, audited approval policy settings and shadow read-back."""

import sqlalchemy as sa

from decisionops.domain.approval_policy import authorize_mode_change, shadow_statistics
from decisionops.domain.cases import clock
from decisionops.store import schema as db
from decisionops.store.override_history import list_overrides

from decisionops.domain.brakes import BRAKE_DEFAULTS

DEFAULT_RULES = {
    "actions": ["replace", "refund"],
    "limit_minor": 3000,
    "undo_minutes": 10,
    **BRAKE_DEFAULTS,
}


def current(connection, store_id):
    versions = db.approval_policy_versions
    row = (
        connection.execute(
            sa.select(versions)
            .where(versions.c.store_id == store_id)
            .order_by(versions.c.version.desc())
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )
    if not row:
        return {"version": 0, "mode": "off", "rules": DEFAULT_RULES.copy()}
    # Versions saved before the brakes existed carry no caps: they get the defaults.
    return {**row, "rules": {**BRAKE_DEFAULTS, **row["rules"]}}


def core(rules):
    return {key: rules[key] for key in ("actions", "limit_minor", "undo_minutes")}


def shadow_report(connection, store_id, *, rules=None):
    observations = db.approval_policy_observations
    versions = db.approval_policy_versions
    reviews = db.reviews
    events = db.case_events
    scope = [observations.c.store_id == store_id, versions.c.mode == "shadow"]
    if rules is not None:
        # Shadow evidence belongs to what the policy decides (actions, limit, undo window).
        # Changing a brake cap does not change those decisions, so it keeps the evidence.
        scope.append(versions.c.rules.contains(core(rules)))
    rows = [
        dict(row)
        for row in connection.execute(
            sa.select(
                observations.c.case_id,
                observations.c.proposal_id,
                observations.c.version,
                observations.c.generation,
                observations.c.decision.label("policy"),
                observations.c.reason,
                reviews.c.decision.label("human"),
                reviews.c.actor.label("reviewer"),
                events.c.details["reason"].astext.label("human_reason"),
            )
            .join(
                versions,
                sa.and_(
                    versions.c.store_id == observations.c.store_id,
                    versions.c.version == observations.c.version,
                ),
            )
            .outerjoin(
                reviews,
                sa.and_(
                    reviews.c.proposal_id == observations.c.proposal_id,
                    ~reviews.c.actor.startswith("policy:"),
                ),
            )
            .outerjoin(
                events,
                sa.and_(
                    events.c.case_id == reviews.c.case_id,
                    events.c.kind == "reviewed",
                    events.c.details["review_id"].astext == reviews.c.id,
                ),
            )
            .where(*scope)
            .order_by(observations.c.created_at.desc())
        ).mappings()
    ]
    # Adjacent shadow configurations may observe the same proposal. The
    # confidence interval and activation gate count each exact proposal once.
    latest_pairs = {}
    for row in rows:
        if row["human"] is not None:
            latest_pairs.setdefault(row["proposal_id"], row)
    return {
        "statistics": shadow_statistics(latest_pairs.values()),
        "observations": rows,
        "overrides": list_overrides(connection, store_id, limit=30),
    }


def save(connection, store_id, actor, mode, rules, expected_version, override_reason=None):
    if not isinstance(actor, str) or not 1 <= len(actor) <= 128:
        raise ValueError("An authenticated manager is required")
    if actor.startswith("system:"):
        # The system may only lower the policy, through a brake. It can never save settings.
        raise ValueError("Only an authenticated manager can change the approval policy")
    rules = {**BRAKE_DEFAULTS, **rules}
    if set(rules) != set(DEFAULT_RULES):
        raise ValueError("Provide actions, amount limit and undo window")
    actions = rules["actions"]
    if (
        not isinstance(actions, list)
        or not actions
        or any(action not in ("replace", "refund") for action in actions)
    ):
        raise ValueError("Automation supports replacement and refund")
    for field, maximum in (
        ("limit_minor", 3000),
        ("undo_minutes", 60),
        ("daily_count", 1000),
        ("daily_total_minor", 1_000_000),
        ("customer_daily_count", 100),
        ("undo_pause_threshold", 100),
        ("hourly_count", 1000),
    ):
        value = rules[field]
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"{field} is outside the automation limit")
    connection.execute(
        sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtext("approval-policy:" + store_id)))
    )
    previous = current(connection, store_id)
    if previous["version"] != expected_version:
        raise ValueError("The approval policy changed. Reload the current version.")
    normalized = {**rules, "actions": sorted(set(actions))}
    report = shadow_report(connection, store_id, rules=normalized)["statistics"]
    activation = authorize_mode_change(
        previous["mode"], mode, report, override_reason=override_reason
    )
    if mode == "on" and previous["mode"] == "on" and core(normalized) != core(previous["rules"]):
        activation = authorize_mode_change(
            "shadow", mode, {"reviewed": 0, "unsafe": 0}, override_reason=override_reason
        )
    connection.execute(
        db.approval_policy_versions.insert().values(
            store_id=store_id,
            version=expected_version + 1,
            mode=mode,
            rules=normalized,
            actor=actor,
            activation=activation,
            created_at=clock(connection),
        )
    )
    return current(connection, store_id)

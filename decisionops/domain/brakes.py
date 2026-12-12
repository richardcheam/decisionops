"""Brakes on automatic approval: caps that pause the policy, and only ever lower it.

When the approval policy is On and a cap is reached, the system moves it to Shadow. It never
raises it: only an authenticated manager can switch it back On, through the audited settings
write. Every pause is a new, immutable policy version whose actor is `system:brake:<reason>`.
"""

from datetime import timedelta

BRAKE_DEFAULTS = {
    "daily_count": 20,  # automatic approvals per rolling 24 hours
    "daily_total_minor": 30000,  # total value of automatic approvals per rolling 24 hours (cents)
    "customer_daily_count": 1,  # automatic approvals for one customer per rolling 24 hours
    "undo_pause_threshold": 3,  # staff undoing automatic approvals in 24 hours that pauses it
}
WINDOW = timedelta(hours=24)
REASONS = ("daily_count", "daily_total", "customer_cap", "staff_undo_rate")
SYSTEM_PREFIX = "system:brake:"


def settings(rules):
    return {key: rules.get(key, default) for key, default in BRAKE_DEFAULTS.items()}


def reason_for(rules, usage, amount_minor):
    """The first cap that approving one more case of this value would exceed, or None.

    `usage` holds the last 24 hours: count, total_minor, customer_count and undone.
    """
    limits = settings(rules)
    if usage["undone"] >= limits["undo_pause_threshold"]:
        return "staff_undo_rate"
    if usage["count"] + 1 > limits["daily_count"]:
        return "daily_count"
    if usage["total_minor"] + amount_minor > limits["daily_total_minor"]:
        return "daily_total"
    if usage["customer_count"] + 1 > limits["customer_daily_count"]:
        return "customer_cap"
    return None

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
    "hourly_count": 5,  # automatic approvals per rolling hour (a spike pauses the policy)
}
SPIKE_FACTOR = 3  # ... or more than this many times the 7-day hourly average
WINDOW = timedelta(hours=24)
REASONS = ("daily_count", "daily_total", "customer_cap", "staff_undo_rate", "rate_spike")
SYSTEM_PREFIX = "system:brake:"


def settings(rules):
    return {key: rules.get(key, default) for key, default in BRAKE_DEFAULTS.items()}


def reason_for(rules, usage, amount_minor):
    """The first cap that approving one more case of this value would exceed, or None.

    `usage` holds the last 24 hours: count, total_minor, customer_count and undone, plus the last
    hour (`hour_count`) and the average per hour over the 7 days before it (`week_hourly_avg`).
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
    return spike(limits, usage)


def spike(limits, usage):
    """'rate_spike' when approvals in the last hour (this one included) are too many or too fast.

    Too many: above the configured hourly limit. Too fast: at least three approvals this hour and more
    than three times the 7-day hourly average. With no history the average is zero, so only the limit
    applies until there are two earlier approvals this hour.
    """
    hour = usage.get("hour_count", 0) + 1
    if hour > limits["hourly_count"]:
        return "rate_spike"
    average = usage.get("week_hourly_avg", 0)
    if hour >= 3 and average > 0 and hour > SPIKE_FACTOR * average:
        return "rate_spike"
    return None

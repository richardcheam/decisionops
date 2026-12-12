"""Customer-level repeat-claimer rule: too many compensations in a window means a person decides.

The order-level condition (`no_previous_compensation`) only looks at the order in question.
This one looks at the customer's other orders as well. Counting is plain code over recorded
resolutions; no model takes part.
"""

from datetime import timedelta

DEFAULT_LIMIT = 2
DEFAULT_WINDOW_DAYS = 90


def dated(rows, operation_dates):
    """Give each resolution its date: its own, else its operation's completion time."""
    return [
        {**row, "created_at": row.get("created_at") or operation_dates.get(row.get("operation_id"))}
        for row in rows
    ]


def compensation_keys(rows, now, window_days):
    """Distinct compensations (one per operation) dated inside the window.

    A resolution with no recorded date counts as recent: an unknown date never clears a claimer.
    """
    since = now - timedelta(days=window_days)
    return {
        row.get("operation_id") or row["id"]
        for row in rows
        if row.get("created_at") is None or row["created_at"] >= since
    }


def within_limit(rows, now, limit, window_days):
    return len(compensation_keys(rows, now, window_days)) < limit

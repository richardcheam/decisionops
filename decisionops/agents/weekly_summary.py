"""Render a weekly summary using only store-scoped aggregates."""

from decisionops.agents.grounding import is_grounded


def summarize(facts, extract=None):
    if extract is not None:
        try:
            result = extract(
                "Summarize this shop's delivery observations in at most three sentences. "
                "Describe patterns visible in the aggregates and say that these records cannot "
                "establish a cause. Use digits for counts and quote dates as supplied. "
                "Do not give advice or invent facts.",
                facts,
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["text"],
                    "properties": {"text": {"type": "string", "maxLength": 800}},
                },
            )
            if (
                isinstance(result, dict)
                and set(result) == {"text"}
                and isinstance(result["text"], str)
                and len(result["text"]) <= 800
                and is_grounded(result["text"], facts)
            ):
                return {"text": result["text"], "source": "model"}
        except (ValueError, RuntimeError, TimeoutError, OSError):
            pass
    week = facts["week"]
    totals = facts["current_week"]
    return {
        "text": f"In the Paris dispatch week starting {week}, {totals['lost']} of "
        f"{totals['parcels']} parcels were marked lost and staff verified "
        f"damage on {totals['damaged']}. The records do not establish a cause.",
        "source": "aggregates",
    }

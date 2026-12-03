"""Rank eligible options for presentation without changing the allowed set."""

REASONS = {
    "replace": "Stock is available to replace the affected items.",
    "refund": "The order and payment records support refunding the affected items.",
    "voucher": "The parcel is late and qualifies for a goodwill voucher.",
    "wait_and_recheck": "The carrier still reports the parcel in transit.",
}


def rank_options(options, ranker=None):
    ranked = [{**option, "reason": REASONS[option["action"]]} for option in options]
    if ranker is None or len(ranked) < 2:
        return ranked

    eligible = {option["action"]: option for option in ranked}
    schema = {
        "type": "object",
        "properties": {
            "ranking": {
                "type": "array",
                "minItems": len(eligible),
                "maxItems": len(eligible),
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": list(eligible)},
                        "reason": {"type": "string", "minLength": 1, "maxLength": 180},
                    },
                    "required": ["action", "reason"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["ranking"],
        "additionalProperties": False,
    }
    try:
        answer = ranker(
            "Rank the supplied eligible resolutions. Give one short reason per option using "
            "only the supplied facts. Return all options exactly once.",
            {"options": ranked},
            schema,
            timeout=4,
        )
        choices = (
            answer.get("ranking")
            if isinstance(answer, dict) and set(answer) == {"ranking"}
            else None
        )
        if not isinstance(choices, list) or len(choices) != len(eligible):
            return ranked
        output = []
        for choice in choices:
            if not isinstance(choice, dict) or set(choice) != {"action", "reason"}:
                return ranked
            action, reason = choice["action"], choice["reason"]
            if not isinstance(action, str) or action not in eligible:
                return ranked
            if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 180:
                return ranked
            output.append({**eligible.pop(action), "reason": " ".join(reason.split())})
        return output
    except Exception:
        # A provider outage must not prevent a staff member from inspecting options.
        return ranked

"""Score claim-abuse flags in euros per 1,000 cases.

A flag holds a claim for a person and never acts. The loss of an arm is the value of every abusive claim it let
through (it would be paid), plus EUR 4 of staff time for every honest customer it held, plus what its model calls
cost. A model call that failed counts as a hold, so an outage costs staff time and never pays out.
"""

HOLD_COST_EUR = 4.0


def value(row):
    return row["value_eur"] if "value_eur" in row else row["order"]["value_eur"]


USD_PER_EUR = 1.0  # immaterial at these amounts: a thousand large-model calls cost about a dollar


def score(rows, flags, costs):
    """``flags``: {case id: bool}; ``costs``: {case id: USD of model calls}. Returns euros per 1,000 cases."""
    paid = sum(value(r) for r in rows if r["label"] == "abuse" and not flags[r["id"]])
    held = sum(r["label"] == "honest" and flags[r["id"]] for r in rows)
    model = sum(costs.get(r["id"], 0.0) for r in rows) / USD_PER_EUR
    scale = 1000 / len(rows)
    return {
        "cases": len(rows),
        "abuse_missed": sum(r["label"] == "abuse" and not flags[r["id"]] for r in rows),
        "abuse_cases": sum(r["label"] == "abuse" for r in rows),
        "honest_held": held,
        "honest_cases": sum(r["label"] == "honest" for r in rows),
        "paid_out_eur": paid * scale,
        "held_eur": held * HOLD_COST_EUR * scale,
        "model_eur": model * scale,
        "total_eur": (paid + held * HOLD_COST_EUR + model) * scale,
    }


def reweighted(rows, flags, costs, abuse_rate):
    """The same flags scored as if only ``abuse_rate`` of claims were abusive (per-class averages, same costs)."""
    abuse = [r for r in rows if r["label"] == "abuse"]
    honest = [r for r in rows if r["label"] == "honest"]
    missed_value = sum(value(r) for r in abuse if not flags[r["id"]]) / len(abuse)
    held_rate = sum(flags[r["id"]] for r in honest) / len(honest)
    model = sum(costs.get(r["id"], 0.0) for r in rows) / len(rows) / USD_PER_EUR
    return 1000 * (abuse_rate * missed_value + (1 - abuse_rate) * held_rate * HOLD_COST_EUR + model)

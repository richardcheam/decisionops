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


# --- Amended scoring (docs/plan/claim-abuse-hypothesis-v2.md, "Amendment") ---------------------------------------
# The balanced test set gives statistical power. Results are re-weighted to a realistic abuse rate and honest holds
# are a constraint: an arm that holds more than MAX_HONEST_HELD of honest customers cannot win.

BASE_RATES = (0.05, 0.02, 0.10)  # primary, then sensitivity
MAX_HONEST_HELD = 0.10
HOLD_COSTS = (4.0, 25.0)  # staff time; staff time plus customer impact. Both are assumptions.


def parts(rows, flags, costs, abuse_rate):
    """Per 1,000 claims at ``abuse_rate``: euros of abuse paid out, honest customers held (a share and a count)."""
    abuse = [r for r in rows if r["label"] == "abuse"]
    honest = [r for r in rows if r["label"] == "honest"]
    paid = sum(value(r) for r in abuse if not flags[r["id"]]) / len(abuse)
    held = sum(bool(flags[r["id"]]) for r in honest) / len(honest)
    model = sum(costs.get(r["id"], 0.0) for r in rows) / len(rows)
    return {
        "paid_out_eur": 1000 * abuse_rate * paid,
        "held_share": held,
        "held_count": 1000 * (1 - abuse_rate) * held,
        "model_eur": 1000 * model / USD_PER_EUR,
    }


def total(piece, hold_cost):
    return piece["paid_out_eur"] + piece["held_count"] * hold_cost + piece["model_eur"]


def eligible(piece):
    return piece["held_share"] <= MAX_HONEST_HELD


def winner(by_arm, abuse_rate=0.05):
    """The eligible arm that pays out least abuse. None when every arm holds too many honest customers."""
    candidates = {
        arm: parts(rows, flags, costs, abuse_rate) for arm, (rows, flags, costs) in by_arm.items()
    }
    ok = {arm: piece for arm, piece in candidates.items() if eligible(piece)}
    return min(ok, key=lambda arm: ok[arm]["paid_out_eur"]) if ok else None


def interval(rows, flags, costs, abuse_rate=0.05, draws=2000, seed=7):
    """95% bootstrap intervals (resampling cases within each class) for paid out per 1,000 and the honest share held."""
    import random

    rng = random.Random(seed)
    abuse = [r for r in rows if r["label"] == "abuse"]
    honest = [r for r in rows if r["label"] == "honest"]
    paid, held = [], []
    for _ in range(draws):
        a = [rng.choice(abuse) for _ in abuse]
        h = [rng.choice(honest) for _ in honest]
        paid.append(1000 * abuse_rate * sum(value(r) for r in a if not flags[r["id"]]) / len(a))
        held.append(sum(bool(flags[r["id"]]) for r in h) / len(h))

    def span(values):
        values = sorted(values)
        return values[int(0.025 * len(values))], values[int(0.975 * len(values)) - 1]

    return {"paid_out_eur": span(paid), "held_share": span(held)}


def caught_of_rules_missed(rows, rules_flags, arm_flags):
    """Share of abusive claims the rules did not flag that this arm did, and how many there were."""
    missed = [r for r in rows if r["label"] == "abuse" and not rules_flags[r["id"]]]
    if not missed:
        return None, 0
    return sum(bool(arm_flags[r["id"]]) for r in missed) / len(missed), len(missed)

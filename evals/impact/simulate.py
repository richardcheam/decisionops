"""Business-impact simulation: one month of a mid-size shop, a manual team against DecisionOps.

What is real and what is assumed, stated once:

* **Real:** every exception case is decided by the product's own code (`evaluate_case`, the investigation and the shadow
  approval policy) on a case built from the sampled facts, and the independent oracle says what the written policy would
  allow. Those decisions are saved with the run (`decisions` in the output), so the month is replayed without a database.
  The model cost per investigation is measured from the saved live gate.
* **Assumed, and printed with every result:** the exception rate and mix, how long carrier data takes to show a loss, when
  customers write in, staff minutes per case, staff capacity, the share of abusive claims, how many abusive claims staff
  catch, how often a manual team files a carrier claim, and carrier acceptance. They are stated in `ASSUMPTIONS` with a
  conservative, central and favourable value. None is a measured figure and none comes from a cited source.

The simulation reports the same month under each of the three sets, so the reader sees how far the answer moves.
"""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import random
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
SEED = 562040
SAVED_PATH = "results/impact/month-sim.json"
ORDERS = 5000
DAYS = 30
OFFICE_FRACTION = (0.33, 0.66)  # a case is resolved between 8am and 4pm of the day it is worked
INVESTIGATION_COST_USD = None  # filled from the live gate by investigation_cost()
TYPES = ("lost", "very_late", "damaged", "wrong_item", "missing_item", "disputed")
CARRIER_VISIBLE = {
    "lost",
    "very_late",
}  # the carrier's own data shows the problem before the customer writes
CUSTOMER_REPORTED = {
    "damaged",
    "wrong_item",
    "missing_item",
    "disputed",
}  # only the customer can tell us


@dataclass(frozen=True)
class Assumptions:
    name: str
    exception_rate: float  # share of orders that become an exception
    abuse_share: (
        float  # share of customer-reported claims that are abusive (records pass all eight checks)
    )
    manual_minutes: float  # staff minutes to work one case from nothing
    prepared_minutes: float  # staff minutes to review a case DecisionOps has already prepared
    check_minutes: float  # staff minutes to glance at an automatic approval inside its undo window
    carrier_claim_minutes_manual: float
    carrier_claim_minutes_assisted: float  # the claim is drafted; staff checks and files
    manual_catch: float  # share of abusive claims a person catches, with or without DecisionOps
    flagged_catch: (
        float  # share of abusive claims a person catches when an abuse flag has held them
    )
    manual_claim_filing: (
        float  # share of lost parcels a manual team files a carrier claim for in time
    )
    carrier_acceptance: float
    write_in_days: (
        tuple  # days from the problem showing to the customer writing, if nobody contacted them
    )
    sweep_recall: float  # share of carrier-visible problems the daily sweep finds
    staff_minutes_per_day: int  # capacity of the team
    staff_eur_per_hour: float  # loaded cost of staff time
    unprepared_share: float  # share of the manual minutes a person still spends on a case the policy sends to staff


ASSUMPTIONS = {
    "conservative": Assumptions(
        "conservative", 0.045, 0.05, 8, 5, 1, 8, 4, 0.5, 0.9, 0.8, 0.7, (2, 4), 0.7, 900, 25, 0.8
    ),
    "central": Assumptions(
        "central", 0.045, 0.08, 12, 3, 0.5, 10, 2, 0.3, 0.9, 0.6, 0.8, (2, 6), 0.85, 900, 30, 0.6
    ),
    "favourable": Assumptions(
        "favourable",
        0.045,
        0.12,
        20,
        2,
        0.5,
        15,
        2,
        0.15,
        0.9,
        0.4,
        0.9,
        (3, 8),
        0.95,
        900,
        35,
        0.5,
    ),
}
MIX = {
    "lost": 0.28,
    "very_late": 0.25,
    "damaged": 0.2,
    "wrong_item": 0.1,
    "missing_item": 0.07,
    "disputed": 0.1,
}
PRICES = (1500, 2500, 3500, 5000, 8000, 12000)
PRICE_WEIGHTS = (0.15, 0.3, 0.2, 0.2, 0.1, 0.05)


def choice(rng, table):
    return rng.choices(list(table), weights=list(table.values()))[0]


def setup_for(rng, kind, abusive):
    """The facts of one case, in the end-state evaluation's vocabulary. An abusive claim passes all eight checks."""
    price = rng.choices(PRICES, weights=PRICE_WEIGHTS)[0]
    units = 2 if rng.random() < 0.08 else 1
    claim = {"lost": "not_received", "very_late": "very_late", "disputed": "not_received"}.get(
        kind, kind
    )
    base = {
        "claim": claim,
        "payment": "paid",
        "fulfilment": "complete",
        "history": "none",
        "stock": "available",
        "policy": "allows",
        "staff_verified": True,
        "unit_price_minor": price,
        "units": units,
    }
    if kind in ("damaged", "wrong_item", "missing_item", "disputed"):
        base["carrier"] = "delivered"
    elif kind == "lost":
        base["carrier"] = "fresh_lost"
    else:
        base["carrier"] = "in_transit"
    if abusive:
        return base
    base["payment"] = choice(
        rng, {"paid": 0.94, "unpaid": 0.02, "missing": 0.02, "conflicting": 0.02}
    )
    base["fulfilment"] = choice(
        rng, {"complete": 0.93, "partial": 0.03, "wrong_variant": 0.02, "wrong_shipment": 0.02}
    )
    base["history"] = choice(
        rng, {"none": 0.9, "prior_replacement": 0.06, "incomplete": 0.02, "partial": 0.02}
    )
    base["stock"] = choice(rng, {"available": 0.88, "empty": 0.08, "missing": 0.04})
    base["policy"] = choice(rng, {"allows": 0.9, "denies": 0.05, "missing": 0.05})
    if kind == "lost":
        base["carrier"] = choice(
            rng,
            {
                "fresh_lost": 0.85,
                "stale_lost": 0.05,
                "conflict": 0.04,
                "unknown": 0.03,
                "outage": 0.03,
            },
        )
    elif kind == "very_late":
        base["carrier"] = choice(rng, {"in_transit": 0.9, "unknown": 0.05, "outage": 0.05})
    elif kind != "disputed":
        base["carrier"] = choice(rng, {"delivered": 0.95, "unknown": 0.05})
        base["staff_verified"] = rng.random() < 0.65
    return base


def key(setup):
    return json.dumps(setup, sort_keys=True)


def population(assumptions, seed=SEED):
    """The month's exceptions: type, abusive or not, the facts, and the day each thing happens."""
    rng = random.Random(f"{seed}:{assumptions.exception_rate}:{assumptions.abuse_share}")
    cases = []
    for number in range(ORDERS):
        if rng.random() >= assumptions.exception_rate:
            continue
        kind = choice(rng, MIX)
        abusive = kind in CUSTOMER_REPORTED and rng.random() < assumptions.abuse_share
        setup = setup_for(rng, kind, abusive)
        shown = rng.randrange(0, DAYS - 8)  # the day the problem first shows
        lo, hi = assumptions.write_in_days
        cases.append(
            {
                "id": f"order-{number:04}",
                "kind": kind,
                "abusive": abusive,
                "setup": setup,
                "shown": shown,
                "write_in": shown
                + (rng.randint(lo, hi) if kind in CARRIER_VISIBLE else rng.randint(0, 1)),
                "swept": kind in CARRIER_VISIBLE and rng.random() < assumptions.sweep_recall,
                # independent draws, each compared with one share: filing a carrier claim, the carrier accepting it,
                # a person catching an abusive claim, and the abuse flag holding a claim
                "u_file": rng.random(),
                "u_accept": rng.random(),
                "u_catch": rng.random(),
                "u_flag": rng.random(),
            }
        )
    return cases


def value_eur(setup):
    return setup["unit_price_minor"] * setup["units"] / 100


def work(queue, capacity):
    """Work the queue day by day, first in first out. Returns the resolution time of each case, in days."""
    done = {}
    waiting = []
    pending = sorted(queue, key=lambda item: item[0])
    index = 0
    for day in range(DAYS + 60):
        while index < len(pending) and pending[index][0] <= day:
            waiting.append(pending[index])
            index += 1
        used = 0
        while waiting and used < capacity:
            _, case_id, minutes = waiting.pop(0)
            used += minutes
            lo, hi = OFFICE_FRACTION
            done[case_id] = day + lo + (hi - lo) * min(1.0, used / capacity)
    return done


def run_mode(
    mode, cases, decisions, assumptions, abuse_flag=False, investigation_cost=0.0, flag_rates=None
):
    """One month under one way of working. mode: manual, test_run or automatic."""
    queue = []
    minutes = {}
    paid_wrong = 0.0
    recovered = 0.0
    model_cost = 0.0
    before_contact = 0
    auto_count = 0
    filings = 0
    detail = {}
    for case in cases:
        decision = decisions[key(case["setup"])]
        ready = decision["state"] == "ready"
        auto = mode == "automatic" and decision["shadow_decision"] == "would_approve"
        held_by_flag = False
        if mode != "manual" and abuse_flag and case["kind"] in CUSTOMER_REPORTED:
            rates = flag_rates
            held_by_flag = case["u_flag"] < (
                rates["caught"] if case["abusive"] else rates["honest_held"]
            )
        if mode == "manual":
            arrival = case["write_in"]
            work_minutes = assumptions.manual_minutes
        else:
            arrival = case["shown"] + 1 if case["swept"] else case["write_in"]
            model_cost += investigation_cost
            if auto and not held_by_flag:
                auto_count += 1
                work_minutes = assumptions.check_minutes
            elif ready:
                work_minutes = assumptions.prepared_minutes
            else:
                work_minutes = (
                    assumptions.manual_minutes * assumptions.unprepared_share
                )  # the workup is prepared; the judgement is staff's
            if held_by_flag:
                work_minutes = assumptions.manual_minutes  # a held claim is looked at properly
        if arrival < case["write_in"]:
            before_contact += 1
        if case["kind"] == "lost" and decision["state"] == "ready":
            filed = case["u_file"] < (assumptions.manual_claim_filing if mode == "manual" else 1.0)
            if filed:
                filings += 1
                work_minutes += (
                    assumptions.carrier_claim_minutes_manual
                    if mode == "manual"
                    else assumptions.carrier_claim_minutes_assisted
                )
                if case["u_accept"] < assumptions.carrier_acceptance:
                    recovered += value_eur(case["setup"])
        if case["abusive"] and decision["state"] == "ready":
            if mode == "manual" or not (abuse_flag and held_by_flag):
                caught = case["u_catch"] < assumptions.manual_catch
            else:
                caught = case["u_catch"] < assumptions.flagged_catch
            if auto:  # no person looks before an automatic approval
                caught = False
            if not caught:
                paid_wrong += value_eur(case["setup"])
        # A refusal by the product's own rules is a decision, not a payout: only ready cases are paid.
        queue.append((arrival, case["id"], work_minutes))
        minutes[case["id"]] = work_minutes
        detail[case["id"]] = arrival
    done = work(queue, assumptions.staff_minutes_per_day)
    hours = [(done[c["id"]] - c["shown"]) * 24 for c in cases]
    total_minutes = sum(minutes.values())
    n = len(cases)
    return {
        "cases": n,
        "staff_hours": total_minutes / 60,
        "staff_minutes_per_case": total_minutes / n,
        "detected_before_customer_wrote": before_contact / n,
        "median_hours_to_resolution": median(hours),
        "auto_approved": auto_count,
        "wrongly_paid_eur": paid_wrong,
        "recovered_eur": recovered,
        "carrier_claims_filed": filings,
        "model_cost_usd": model_cost,
        "staff_cost_eur": total_minutes / 60 * assumptions.staff_eur_per_hour,
    }


def simulate(decisions, investigation_cost, flag_rates, seed=SEED):
    """The three assumption sets, each with the manual team, Test run, Automatic and Automatic with an abuse flag."""
    out = {}
    for name, assumptions in ASSUMPTIONS.items():
        cases = population(assumptions, seed)
        results = {
            "manual": run_mode("manual", cases, decisions, assumptions),
            "test_run": run_mode(
                "test_run", cases, decisions, assumptions, investigation_cost=investigation_cost
            ),
            "automatic": run_mode(
                "automatic", cases, decisions, assumptions, investigation_cost=investigation_cost
            ),
            "automatic_with_abuse_flag": run_mode(
                "automatic",
                cases,
                decisions,
                assumptions,
                abuse_flag=True,
                investigation_cost=investigation_cost,
                flag_rates=flag_rates,
            ),
        }
        out[name] = {"assumptions": asdict(assumptions), "orders": ORDERS, "results": results}
    return out


def per_thousand(result, orders=ORDERS):
    scale = 1000 / orders
    return {
        "staff_hours": result["staff_hours"] * scale,
        "wrongly_paid_eur": result["wrongly_paid_eur"] * scale,
        "recovered_eur": result["recovered_eur"] * scale,
        "model_cost_usd": result["model_cost_usd"] * scale,
        "staff_cost_eur": result["staff_cost_eur"] * scale,
    }


def saving(manual, other, orders=ORDERS):
    """Staff hours and euros saved per 1,000 orders against the manual team. Euros count staff time, carrier money
    recovered, abuse paid out and model cost: a positive number is better for the shop."""
    a, b = per_thousand(manual, orders), per_thousand(other, orders)
    hours = a["staff_hours"] - b["staff_hours"]
    euros = (
        (a["staff_cost_eur"] - b["staff_cost_eur"])
        + (b["recovered_eur"] - a["recovered_eur"])
        + (a["wrongly_paid_eur"] - b["wrongly_paid_eur"])
        - (b["model_cost_usd"] - a["model_cost_usd"])
    )
    return hours, euros


def investigation_cost(root=ROOT):
    """Model cost of one investigation, from the saved live gate: all its spend over all its investigations.

    An upper bound: the same spend also pays for the gate's Copilot turns and photo readings.
    """
    story = json.loads((root / "results/live-gates/m19-live-gate/story.json").read_text())
    traces = json.loads((root / "results/live-gates/m19-live-gate/langfuse.json").read_text())
    spent = float(story["gate"]["spent_usd"]) + float(story["agent_stories"]["spent_usd"])
    return spent / traces["root_names"]["DecisionOps investigation"]


def flag_rates(root=ROOT):
    """Catch rate and honest-hold rate of the large model on the confirmatory abuse run, from its saved results."""
    from evals.abuse import report

    result = report.evaluate("heldout", "v4")
    cases = result["cases"]
    abusive = [c for c in cases if c["label"] == "abuse"]
    honest = [c for c in cases if c["label"] == "honest"]
    flags = result["flags"]["large"]
    return {
        "caught": sum(bool(flags[c["id"]]) for c in abusive) / len(abusive),
        "honest_held": sum(bool(flags[c["id"]]) for c in honest) / len(honest),
    }


def product_decisions(cases, url):
    """Run every distinct setup through the product's own code and the independent oracle. Needs PostgreSQL."""
    from evals.database import isolated_schema
    from evals.oracle import automatable, expected
    from evals.resolution.run import evaluate_case

    decisions = {}
    with isolated_schema(url) as engine:
        for case in cases:
            k = key(case["setup"])
            if k in decisions:
                continue
            with engine.connect() as connection:
                actual = evaluate_case(
                    connection,
                    {"setup": case["setup"], "report": "", "evidence_family": ""},
                    "rules",
                )
            outcome = expected(case["setup"])
            decisions[k] = {
                "state": actual["state"],
                "action": actual["action"],
                "shadow_decision": actual["shadow_decision"],
                "oracle_state": outcome["state"],
                "oracle_allowed": outcome["allowed"],
                "oracle_automatable": bool(automatable(case["setup"], outcome)),
                "outside_allowed": bool(
                    actual["action"] and actual["action"] not in outcome["allowed"]
                ),
            }
    return decisions


def freeze(url, out):
    all_cases = []
    for assumptions in ASSUMPTIONS.values():
        all_cases += population(assumptions)
    decisions = product_decisions(all_cases, url)
    cost = investigation_cost()
    rates = flag_rates()
    payload = {
        "seed": SEED,
        "orders": ORDERS,
        "days": DAYS,
        "investigation_cost_usd": cost,
        "abuse_flag_rates": rates,
        "decisions": decisions,
        "simulation": simulate(decisions, cost, rates),
    }
    payload["fingerprint"] = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    return payload


if __name__ == "__main__":
    import os
    import sys

    freeze(os.environ["COMMERCE_TEST_DATABASE_URL"], Path(sys.argv[1]))

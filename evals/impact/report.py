"""Render the business-impact simulation from its saved run: the evaluation section and the README line."""

import json
from pathlib import Path

from evals.impact.simulate import per_thousand, saving

ROOT = Path(__file__).resolve().parents[2]
SAVED = "results/impact/month-sim.json"
MODES = (
    ("manual", "Manual team"),
    ("test_run", "DecisionOps, Test run"),
    ("automatic", "DecisionOps, Automatic"),
    ("automatic_with_abuse_flag", "Automatic with an abuse flag (eval-only)"),
)


def read(root=ROOT):
    path = root / SAVED
    return json.loads(path.read_text()) if path.exists() else None


def savings(saved, mode="automatic"):
    """Hours and euros saved per 1,000 orders against the manual team, for each assumption set."""
    out = {}
    for name, run in saved["simulation"].items():
        out[name] = saving(run["results"]["manual"], run["results"][mode], saved["orders"])
    return out


def headline(root=ROOT):
    saved = read(root)
    if saved is None:
        return None
    figures = savings(saved)
    hours, euros = figures["central"]
    low = min(figures.values(), key=lambda v: v[1])
    high = max(figures.values(), key=lambda v: v[1])
    central = saved["simulation"]["central"]["results"]
    return (
        f"- **Simulated month ({saved['orders']:,} orders, about {central['manual']['cases']} exceptions).** With the approval policy "
        f"Automatic, DecisionOps saves about {hours:.1f} staff hours and €{euros:,.0f} per 1,000 orders against a manual team, "
        f"and finds {central['automatic']['detected_before_customer_wrote']:.0%} of problems before the customer writes. "
        f"Across the conservative and favourable assumption sets: {low[0]:.1f} to {high[0]:.1f} hours, €{low[1]:,.0f} to "
        f"€{high[1]:,.0f}. The decisions are the product's own code on simulated cases; staff minutes, write-in delays and abuse "
        f"rates are stated assumptions ([method and assumptions](docs/evaluation.md#business-impact-simulated-month))."
    )


def assumption_table(saved):
    rows = [
        ("Exception rate (share of orders)", "exception_rate", "{:.1%}"),
        ("Abusive share of customer-reported claims", "abuse_share", "{:.0%}"),
        ("Staff minutes to work a case from nothing", "manual_minutes", "{:g}"),
        ("Staff minutes to review a prepared case", "prepared_minutes", "{:g}"),
        (
            "Share of the manual minutes still spent on a case the policy sends to staff",
            "unprepared_share",
            "{:.0%}",
        ),
        ("Staff minutes to glance at an automatic approval", "check_minutes", "{:g}"),
        ("Staff minutes to file a carrier claim, manual or assisted", None, None),
        ("Share of abusive claims a person catches", "manual_catch", "{:.0%}"),
        (
            "Share of lost parcels a manual team files a carrier claim for",
            "manual_claim_filing",
            "{:.0%}",
        ),
        ("Carrier acceptance of a filed claim", "carrier_acceptance", "{:.0%}"),
        (
            "Days from the problem showing to the customer writing (carrier-visible problems)",
            "write_in_days",
            "{}-{}",
        ),
        ("Share of carrier-visible problems the daily sweep finds", "sweep_recall", "{:.0%}"),
        ("Team capacity, staff minutes per day", "staff_minutes_per_day", "{:g}"),
        ("Loaded staff cost, € per hour", "staff_eur_per_hour", "{:g}"),
    ]
    names = list(saved["simulation"])
    lines = ["| Assumption | " + " | ".join(names) + " |", "|---|" + "---:|" * len(names)]
    for label, field, form in rows:
        cells = []
        for name in names:
            a = saved["simulation"][name]["assumptions"]
            if field is None:
                cells.append(
                    f"{a['carrier_claim_minutes_manual']:g} / {a['carrier_claim_minutes_assisted']:g}"
                )
            elif field == "write_in_days":
                cells.append(form.format(*a[field]))
            else:
                cells.append(form.format(a[field]))
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return lines


def result_table(run, orders):
    lines = [
        "| Way of working | Staff hours per 1,000 orders | Staff minutes per case | Found before the customer wrote | Median hours to resolution | € abuse paid out per 1,000 orders | € recovered from carriers per 1,000 orders | Model cost per 1,000 orders |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mode, label in MODES:
        r = run["results"][mode]
        p = per_thousand(r, orders)
        lines.append(
            f"| {label} | {p['staff_hours']:.1f} | {r['staff_minutes_per_case']:.1f} | "
            f"{r['detected_before_customer_wrote']:.0%} | {r['median_hours_to_resolution']:.0f} | "
            f"€{p['wrongly_paid_eur']:,.0f} | €{p['recovered_eur']:,.0f} | ${p['model_cost_usd']:.2f} |"
        )
    return lines


def render(root=ROOT):
    saved = read(root)
    if saved is None:
        return ""
    central = saved["simulation"]["central"]
    cases = {n: v["results"]["manual"]["cases"] for n, v in saved["simulation"].items()}
    lines = [
        "## Business impact (simulated month)",
        "",
        f"One month of a mid-size shop: {saved['orders']:,} orders, an exception rate of about 4.5% (lost parcels, late parcels, damaged "
        "items, wrong items, missing items and disputed deliveries, some of the customer-reported claims abusive and clean on paper), "
        "carrier events over time, and customers who write in after a few days if nobody has contacted them. The manual team works each "
        "case from nothing once the customer writes. DecisionOps runs the daily sweep, prepares each case, and the approval policy is "
        "either in Test run (staff still decide every case) or Automatic.",
        "",
        "**What is real.** Every exception is built from sampled facts and decided by the product's own code (the investigation, the "
        "resolution policy, the shadow approval policy), and the independent oracle says what the written policy allows. "
        f"{len(saved['decisions'])} distinct situations were run; none produced a decision outside what the oracle allows. The model "
        f"cost per investigation (${saved['investigation_cost_usd']:.4f}) is measured from the saved live gate, an upper bound because the "
        "same spend also paid for Copilot turns and photo readings.",
        "",
        "**What is assumed.** Everything about time, people and money: the exception mix, when carrier data shows a loss, when customers "
        "write in, staff minutes, team capacity, how many abusive claims a person catches, how often a manual team files a carrier claim "
        "and how often the carrier accepts. They come from no cited source and no measurement. They are printed here in three sets so the "
        "reader sees how far the answer moves; the central set is a guess, not a benchmark.",
        "",
        *assumption_table(saved),
        "",
        f"Central set: about {cases['central']} exceptions in the month. Per 1,000 orders:",
        "",
        *result_table(central, saved["orders"]),
        "",
        "Saved against the manual team per 1,000 orders (staff time valued at the loaded rate, plus carrier money recovered, plus abuse not paid out, minus model cost):",
        "",
        "| Assumption set | Test run | Automatic | Automatic with an abuse flag (eval-only) |",
        "|---|---:|---:|---:|",
    ]
    for name, run in saved["simulation"].items():
        cells = []
        for mode in ("test_run", "automatic", "automatic_with_abuse_flag"):
            hours, euros = saving(run["results"]["manual"], run["results"][mode], saved["orders"])
            cells.append(f"{hours:.1f} h, €{euros:,.0f}")
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "What the numbers say, and do not say:",
        "",
        "- Most of the saving is staff time and carrier claims filed in time, and both come from assumptions about people. The finding that "
        "does not depend on an assumed rate is structural: the policy auto-approves only a confirmed-loss replacement worth at most €30, so "
        f"in the central month it approved {central['results']['automatic']['auto_approved']} of {cases['central']} cases and the rest "
        "went to a person.",
        "- Abuse paid out is the same for the manual team, Test run and Automatic, because every abusive claim in this model passes the "
        "eight checks and no person looks before an automatic approval of a confirmed loss, where abuse cannot occur. Automatic did not "
        "pay more abuse than the manual team. The abuse flag is not part of the product; its rows use the catch and honest-hold rates of "
        f"the large model on the confirmatory run ({saved['abuse_flag_rates']['caught']:.0%} and {saved['abuse_flag_rates']['honest_held']:.1%}) "
        "and are labelled eval-only.",
        "- The daily caps and the brakes are not modelled, nor are customers' reactions to a late or wrong reply, photo readings, Copilot "
        "turns, or refunds as against replacements: every compensated case costs its item's value.",
        "- The median time to resolution is dominated by the assumed delay before customers write in. It measures the effect of finding "
        "carrier-visible problems early, not a measured service level.",
        "",
    ]
    return "\n".join(lines)

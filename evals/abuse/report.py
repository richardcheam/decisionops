"""Render the claim-abuse section of docs/evaluation.md from the saved runs."""

import json

from evals.abuse.generate import ROOT
from evals.abuse.run import DESIGNS, arms
from evals.abuse.score import HOLD_COST_EUR, reweighted, score

ARMS = ("rules", "small", "large", "cascade")
RESULTS = ROOT / "results/claim-abuse"
LABELS = {
    "rules": "Rules only",
    "small": "Small model",
    "large": "Large model",
    "cascade": "Cascade",
}


def read(split, design="v1"):
    path = RESULTS / f"{DESIGNS[design]['prefix']}{split}.jsonl"
    if not path.exists():
        return None
    return {row["id"]: row for row in (json.loads(line) for line in path.read_text().splitlines())}


def evaluate(split, design="v1"):
    """Per-arm flags and costs, the scores and the breakdown by case type. None before the run exists."""
    saved = read(split, design)
    if saved is None:
        return None
    cases, _ = DESIGNS[design]["load"](split)
    cases = [case for case in cases if case["id"] in saved]
    flags = {arm: {} for arm in ARMS}
    costs = {arm: {} for arm in ARMS}
    escalated = 0
    models = {}
    for case in cases:
        answers = saved[case["id"]]["calls"]
        models = {role: answer["model"] for role, answer in answers.items()}
        outcome, escalate = arms(case, answers["small"], answers["large"], design)
        escalated += escalate
        for arm, (flag, cost) in outcome.items():
            flags[arm][case["id"]], costs[arm][case["id"]] = flag, cost
    errors = sum(a["error"] is not None for row in saved.values() for a in row["calls"].values())
    return {
        "cases": cases,
        "flags": flags,
        "scores": {arm: score(cases, flags[arm], costs[arm]) for arm in ARMS},
        "low": {arm: reweighted(cases, flags[arm], costs[arm], 0.05) for arm in ARMS},
        "escalated": escalated,
        "models": models,
        "errors": errors,
    }


def verdict(held):
    large, cascade = held["scores"]["large"], held["scores"]["cascade"]
    return (
        cascade["total_eur"] <= 1.10 * large["total_eur"],
        cascade["model_eur"] < 0.5 * large["model_eur"],
    )


def table(result):
    lines = [
        "| Arm | Abusive claims paid out | Honest customers held | Paid out | Held (EUR 4 each) | Model calls | **Total** |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in ARMS:
        s = result["scores"][arm]
        lines.append(
            f"| {LABELS[arm]} | {s['abuse_missed']}/{s['abuse_cases']} | {s['honest_held']}/{s['honest_cases']} | "
            f"€{s['paid_out_eur']:,.0f} | €{s['held_eur']:,.0f} | €{s['model_eur']:,.2f} | **€{s['total_eur']:,.0f}** |"
        )
    return lines


def by_type(result, arm="cascade"):
    """Euros per 1,000 cases the arm loses, by kind of case. v1 cases carry a pattern; v2 cases are grouped by claim type."""
    cases, flags = result["cases"], result["flags"][arm]
    scale = 1000 / len(cases)
    totals = {}
    for case in cases:
        kind = case.get("pattern") or case["structured"]["claim_type"]
        key = (kind, "paid out" if case["label"] == "abuse" else "held")
        if case["label"] == "abuse" and not flags[case["id"]]:
            value = case["value_eur"] if "value_eur" in case else case["order"]["value_eur"]
            totals[key] = totals.get(key, 0) + value * scale
        if case["label"] == "honest" and flags[case["id"]]:
            totals[key] = totals.get(key, 0) + HOLD_COST_EUR * scale
    return totals


def breakdown(result, arm):
    totals = by_type(result, arm)
    return ", ".join(
        f"{kind} ({what}) €{value:,.0f}"
        for (kind, what), value in sorted(totals.items(), key=lambda i: -i[1])
    )


def design_section(name, title, intro, hypothesis_note=""):
    dev, held = evaluate("dev", name), evaluate("heldout", name)
    if dev is None and held is None:
        return []
    lines = [f"### {title}", "", intro, ""]
    for label, result in (("Development", dev), ("Held-out, run once", held)):
        if not result:
            continue
        lines += [f"#### {label} ({len(result['cases'])} cases)", "", *table(result), ""]
        lines.append(
            f"Small model {result['models'].get('small')}, large model {result['models'].get('large')}. The cascade asked the large model on "
            f"{result['escalated']}/{len(result['cases'])} cases. Failed model calls (held for a person): {result['errors']}."
        )
        lines.append("")
        lines.append(
            "Where the loss comes from. Large model: "
            + breakdown(result, "large")
            + ". Cascade: "
            + breakdown(result, "cascade")
            + "."
        )
        lines.append("")
    if held:
        loss_ok, cost_ok = verdict(held)
        large, cascade = held["scores"]["large"], held["scores"]["cascade"]
        outcome = (
            "The hypothesis held."
            if loss_ok and cost_ok
            else "The hypothesis did not hold. "
            + (
                "The cascade's loss is more than 10% above the large model's. "
                if not loss_ok
                else ""
            )
            + ("Its model cost is not under half of the large model's." if not cost_ok else "")
        )
        lines += [
            f"Held-out: cascade total €{cascade['total_eur']:,.0f} against €{large['total_eur']:,.0f} for the large model "
            f"({cascade['total_eur'] / large['total_eur'] - 1:+.1%}); its model cost is {cascade['model_eur'] / large['model_eur']:.0%} "
            f"of the large model's. **{outcome}**",
            "",
            "At 5% abusive claims the same flags cost per 1,000 cases: "
            + ", ".join(f"{LABELS[a].lower()} €{held['low'][a]:,.0f}" for a in ARMS)
            + ".",
            "",
        ]
    if hypothesis_note:
        lines += [hypothesis_note, ""]
    return lines


V1_INTRO = (
    "First design, now treated as development. Records pass all eight checks; the abuse signals sit in structured fields "
    "(signature name, house number, claim counts), which a rules arm reads for free. 120 generated cases, 60 and 60, half abusive. "
    "Hypothesis ([plan](plan/claim-abuse-hypothesis.md)), written before its held-out run: cascade total within 10% of the large "
    "model's, at under 50% of its model cost."
)
V2_INTRO = (
    "Redesign after the first result. The abuse signals exist only in unstructured inputs: the carrier's free-text note, the "
    "transcribed photos and how the customer words the message. The rules arm sees structured fields only (claim counts, account "
    "age). Labels come from hidden facts through `evals/abuse/facts.py`, a script that neither the rules nor the prompts import, and "
    "are stored in separate files. 60 dev and 120 held-out cases, half abusive, a third in French. Same arms, same scoring, same "
    "hypothesis ([plan](plan/claim-abuse-hypothesis-v2.md)), committed before the held-out run."
)


def render():
    v2 = design_section("v2", "Redesigned set (unstructured signals)", V2_INTRO)
    v1 = design_section("v1", "First design (now development)", V1_INTRO)
    if not v1 and not v2:
        return ""
    lines = [
        "## Claim abuse: does a cascade pay off?",
        "",
        "Records that pass all eight checks, evidence that says abuse or says honest. Every arm only returns a flag that holds the "
        f"claim for a person. Euros per 1,000 cases: the value of abusive claims not flagged, plus EUR {HOLD_COST_EUR:.0f} of staff "
        "time per honest customer held, plus model cost.",
        "",
        *v2,
        *v1,
        "Both sets are generated by the author, so they show how the arms compare and not how real abuse looks. "
        "Nova Micro's first dev run on v1 failed to parse (it wrapped its JSON in a code fence and an explanation); a one-line "
        "reply-format instruction, written on dev, fixed that (`results/claim-abuse/dev-first-small-model-parse-failures.jsonl`). "
        "The cascade rows are computed from the two models' saved answers: at temperature 0 the large model's answer is the one a "
        "selective dispatch would get.",
        "",
    ]
    return "\n".join(lines)

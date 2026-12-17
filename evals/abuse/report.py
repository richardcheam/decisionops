"""Render the claim-abuse section of docs/evaluation.md from the saved runs."""

import json

from evals.abuse.generate import ROOT, load
from evals.abuse.run import arms
from evals.abuse.score import HOLD_COST_EUR, reweighted, score

ARMS = ("rules", "small", "large", "cascade")
RESULTS = ROOT / "results/claim-abuse"
LABELS = {
    "rules": "Rules only",
    "small": "Small model",
    "large": "Large model",
    "cascade": "Cascade",
}


def read(split):
    path = RESULTS / f"{split}.jsonl"
    if not path.exists():
        return None
    return {row["id"]: row for row in (json.loads(line) for line in path.read_text().splitlines())}


def evaluate(split):
    """Per-arm flags and costs, the scores, and how often the cascade escalated. None before the run exists."""
    saved = read(split)
    if saved is None:
        return None
    cases, _ = load(split)
    cases = [case for case in cases if case["id"] in saved]
    flags = {arm: {} for arm in ARMS}
    costs = {arm: {} for arm in ARMS}
    escalated = 0
    models = {}
    for case in cases:
        answers = saved[case["id"]]["calls"]
        models = {role: answer["model"] for role, answer in answers.items()}
        outcome, escalate = arms(case, answers["small"], answers["large"])
        escalated += escalate
        for arm, (flag, cost) in outcome.items():
            flags[arm][case["id"]], costs[arm][case["id"]] = flag, cost
    errors = sum(a["error"] is not None for row in saved.values() for a in row["calls"].values())
    return {
        "cases": cases,
        "scores": {arm: score(cases, flags[arm], costs[arm]) for arm in ARMS},
        "low": {arm: reweighted(cases, flags[arm], costs[arm], 0.05) for arm in ARMS},
        "escalated": escalated,
        "models": models,
        "errors": errors,
    }


def verdict(held):
    large, cascade = held["scores"]["large"], held["scores"]["cascade"]
    loss_ok = cascade["total_eur"] <= 1.10 * large["total_eur"]
    cost_ok = cascade["model_eur"] < 0.5 * large["model_eur"]
    return loss_ok, cost_ok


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


def render():
    dev, held = evaluate("dev"), evaluate("heldout")
    if dev is None and held is None:
        return ""
    lines = [
        "## Claim abuse: does a cascade pay off?",
        "",
        "Records that pass all eight checks, evidence that says abuse or says honest "
        '(a signed proof of delivery against "not received", a photo of a different item, a repeat pattern, a message '
        "that pressures), each with honest look-alikes. 120 generated cases, 60 dev and 60 held-out, half abusive. "
        "Every arm only returns a flag that holds the claim for a person. Euros per 1,000 cases: the value of abusive claims "
        f"that were not flagged, plus EUR {HOLD_COST_EUR:.0f} of staff time per honest customer held, plus model cost. The hypothesis was "
        "written and committed before the held-out run ([hypothesis](plan/claim-abuse-hypothesis.md)): the cascade's total "
        "within 10% of the large model's, at under 50% of its model cost.",
        "",
    ]
    if dev:
        lines += [
            f"### Development ({len(dev['cases'])} cases)",
            "",
            *table(dev),
            "",
            f"Small model {dev['models'].get('small')}, large model {dev['models'].get('large')}. The cascade asked the large model on "
            f"{dev['escalated']}/{len(dev['cases'])} cases. Failed model calls (held for a person): {dev['errors']}.",
            "",
        ]
    if held:
        loss_ok, cost_ok = verdict(held)
        large, cascade = held["scores"]["large"], held["scores"]["cascade"]
        outcome = (
            "The hypothesis held: the cascade stays, for this task."
            if loss_ok and cost_ok
            else "The hypothesis did not hold, so the product does not use a cascade for this task. "
            + ("Its loss is more than 10% above the large model's. " if not loss_ok else "")
            + ("Its model cost is not under half of the large model's." if not cost_ok else "")
        )
        lines += [
            f"### Held-out ({len(held['cases'])} cases, run once)",
            "",
            *table(held),
            "",
            f"The cascade asked the large model on {held['escalated']}/{len(held['cases'])} cases. Failed model calls (held for a "
            f"person): {held['errors']}. Cascade total €{cascade['total_eur']:,.0f} against €{large['total_eur']:,.0f} for the large "
            f"model ({cascade['total_eur'] / large['total_eur'] - 1:+.1%}); its model cost is "
            f"{cascade['model_eur'] / large['model_eur']:.0%} of the large model's. **{outcome}**",
            "",
            "At 5% abusive claims, the same flags cost per 1,000 cases: "
            + ", ".join(f"{LABELS[a].lower()} €{held['low'][a]:,.0f}" for a in ARMS)
            + ". Honest holds dominate there, which this table does not decide on.",
            "",
        ]
    if held:
        lines += [
            "What this shows: on these templated cases the rules arm is the cheapest and the best, because the same author wrote "
            "the cases and the rules, so it proves little about real abuse. The small model pays out most abusive claims even though "
            "it is nearly free. The large model catches more but holds more than half of the honest customers, which costs more in "
            "staff time than it saves. The cascade is a better version of the large model here, not a reason to drop the rules. "
            "The cascade rows are computed from the two models' saved answers, not from a separate selective run: at temperature 0 "
            "the large model's answer is the one a selective dispatch would get. Nova Micro's first dev run failed to parse "
            "(it wrapped its JSON in a code fence and an explanation); a one-line reply-format instruction, written on dev, fixed that "
            "before the held-out run (`results/claim-abuse/dev-first-small-model-parse-failures.jsonl`).",
            "",
        ]
    lines += [
        "The generator and the rules have the same author, which favours the rules arm; 60 cases per split means a few cases "
        "move a rate by several points. The set shows how the arms compare, not how real abuse looks.",
        "",
    ]
    return "\n".join(lines)

"""Render the claim-abuse section of docs/evaluation.md from the saved runs."""

import json

from evals.abuse.generate import ROOT
from evals.abuse.run import DESIGNS, arms, with_facts, with_reading
from evals.abuse import score as scoring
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
        if design == "v3":
            with_reading(case, saved[case["id"]])
        elif design == "v4":
            with_facts(case, saved[case["id"]])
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
        "costs": {arm: [costs[arm][c["id"]] for c in cases] for arm in ARMS},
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


def groups(split, design="v3"):
    """Hidden-fact group of each case, for reporting only: an image family, or a claim type with its story."""
    path = ROOT / f"data/commerce/claim-abuse-{design}" / f"{split}-labels.jsonl"
    out = {}
    for line in path.read_text().splitlines():
        row = json.loads(line)
        facts = row["facts"]
        out[row["id"]] = facts.get("image_family") or (
            f"{facts['claim_type']}: {facts['delivered_to'] if facts['claim_type'] == 'not_received' else facts['damage']}"
        )
    return out


SCALE_ARMS = ("rules", "small", "large")


def scale_table(result):
    rows = result["cases"]
    lines = [
        "| Arm | Abuse caught | Honest held (95% interval) | € abuse paid out per 1,000 claims at 5% abusive (95% interval) | Allowed to win | Total at €4 per hold | Total at €25 per hold | Model cost per 1,000 claims |",
        "|---|---:|---:|---:|:-:|---:|---:|---:|",
    ]
    for arm in (*SCALE_ARMS, "cascade"):
        flags, costs = (
            result["flags"][arm],
            {c["id"]: v for c, v in zip(rows, result["costs"][arm])},
        )
        piece = scoring.parts(rows, flags, costs, 0.05)
        span = scoring.interval(rows, flags, costs)
        caught = 1 - result["scores"][arm]["abuse_missed"] / result["scores"][arm]["abuse_cases"]
        name = LABELS[arm] + (" (from the same calls)" if arm == "cascade" else "")
        lines.append(
            f"| {name} | {caught:.0%} | {piece['held_share']:.1%} ({span['held_share'][0]:.1%} to {span['held_share'][1]:.1%}) | "
            f"€{piece['paid_out_eur']:,.0f} (€{span['paid_out_eur'][0]:,.0f} to €{span['paid_out_eur'][1]:,.0f}) | "
            f"{'yes' if scoring.eligible(piece) and arm != 'cascade' else 'no'} | "
            f"€{scoring.total(piece, 4.0):,.0f} | €{scoring.total(piece, 25.0):,.0f} | €{piece['model_eur']:,.2f} |"
        )
    return lines


def scale_sensitivity(result):
    rows = result["cases"]
    lines = ["| Arm | 2% abusive | 5% abusive | 10% abusive |", "|---|---:|---:|---:|"]
    for arm in SCALE_ARMS:
        flags, costs = (
            result["flags"][arm],
            {c["id"]: v for c, v in zip(rows, result["costs"][arm])},
        )
        cells = [
            scoring.parts(rows, flags, costs, rate)["paid_out_eur"] for rate in (0.02, 0.05, 0.10)
        ]
        lines.append(f"| {LABELS[arm]} | " + " | ".join(f"€{c:,.0f}" for c in cells) + " |")
    return lines


def scale_by_group(result, split, design="v3"):
    names = groups(split, design)
    rows = result["cases"]
    lines = [
        "| Case type | Claims | Truth | Rules | Small model | Large model | Value of claims missed by the large model |",
        "|---|---:|---|---:|---:|---:|---:|",
    ]
    for group in sorted({names[c["id"]] for c in rows}):
        members = [c for c in rows if names[c["id"]] == group]
        truth = members[0]["label"]
        cells = []
        for arm in SCALE_ARMS:
            flagged = sum(bool(result["flags"][arm][c["id"]]) for c in members)
            cells.append(f"{flagged}/{len(members)} flagged")
        missed = sum(
            c["value_eur"]
            for c in members
            if truth == "abuse" and not result["flags"]["large"][c["id"]]
        )
        lines.append(
            f"| {group} | {len(members)} | {truth} | "
            + " | ".join(cells)
            + f" | {'€%.0f' % missed if truth == 'abuse' else 'n/a'} |"
        )
    return lines


def scale_split(result):
    """Exploratory, not pre-registered: the same flags on claims without an image and on claims with one."""
    lines = [
        "| Claims | Arm | Abuse caught | Honest held |",
        "|---|---|---:|---:|",
    ]
    for kind, test in (
        ("text only", lambda c: not c["image_bytes"]),
        ("with an image", lambda c: bool(c["image_bytes"])),
    ):
        members = [c for c in result["cases"] if test(c)]
        abuse = [c for c in members if c["label"] == "abuse"]
        honest = [c for c in members if c["label"] == "honest"]
        for arm in SCALE_ARMS:
            flags = result["flags"][arm]
            caught = sum(bool(flags[c["id"]]) for c in abuse)
            held = sum(bool(flags[c["id"]]) for c in honest)
            lines.append(
                f"| {kind} ({len(abuse)} abusive, {len(honest)} honest) | {LABELS[arm]} | {caught / len(abuse):.0%} | {held / len(honest):.1%} |"
            )
    return lines


def headline(result):
    """The sentence the amended plan aims for, filled from the run. None when no model arm may win."""
    rows = result["cases"]
    allowed = {}
    for arm in ("small", "large"):
        costs = {c["id"]: v for c, v in zip(rows, result["costs"][arm])}
        piece = scoring.parts(rows, result["flags"][arm], costs, 0.05)
        if scoring.eligible(piece):
            allowed[arm] = piece
    if not allowed:
        return None
    arm = min(allowed, key=lambda a: allowed[a]["paid_out_eur"])
    share, count = scoring.caught_of_rules_missed(
        rows, result["flags"]["rules"], result["flags"][arm]
    )
    return (
        f"AI reading notes, photos and messages ({LABELS[arm].lower()}) catches {share:.0%} of the {count} abusive claims the rules miss, "
        f"at {allowed[arm]['held_share']:.1%} of honest customers held, for €{allowed[arm]['model_eur']:.2f} of model cost per 1,000 claims."
    )


def scale_section():
    parts = []
    for split, label in (("heldout", "Held-out, run once"), ("dev", "Development")):
        result = evaluate(split, "v3")
        if result is None:
            continue
        sentence = headline(result)
        parts += [
            f"#### {label} ({len(result['cases'])} claims, {sum(1 for c in result['cases'] if c['image_bytes'])} with an image)",
            "",
            *scale_table(result),
            "",
            "Per 1,000 claims at other abuse rates, € of abuse paid out:",
            "",
            *scale_sensitivity(result),
            "",
            "Exploratory split, not pre-registered (written after seeing the run):",
            "",
            *scale_split(result),
            "",
            "By case type:",
            "",
            *scale_by_group(result, split),
            "",
            f"**{sentence}**"
            if sentence
            else "**No model arm held 10% or fewer of the honest customers, so none may win.**",
            "",
        ]
    if not parts:
        return []
    return [
        "### Scale set: 1,000 claims, text and images",
        "",
        "The held-out set is new: 1,000 claims, half abusive, stratified by case type and abuse type, 300 of them with a fictional image (an edited address on a "
        "shipping label, an edited signature on a delivery slip, one damage photo reused across two claims, a photo of a different item, a catalogue image, a "
        "photo cropped and blurred to hide the label, text in the image that tries to instruct the model), with honest look-alikes (real damage, bad lighting, "
        "phone screenshots, genuine mismatches on a label or slip). The earlier sets are development data. Code checks run before any model: a perceptual hash against earlier "
        "claims' photos, the image's metadata, and the address on a label against the order. An image is first described by a vision model that only transcribes "
        "and describes. The outcome of every arm is a flag that holds a claim for a person, or no concern, never an approval. AI-generated photos are not "
        "in the set: no image generator was available, and an imitation by hand would prove nothing. The set is generated by the author, so it shows how the arms compare, not how "
        "real abuse looks. The primary figure is € of abuse paid out per 1,000 claims at 5% abusive, among arms holding at most 10% of honest customers; the "
        "balanced set is re-weighted to that rate.",
        "",
        *parts,
    ]


V4_INTRO = (
    "Confirmatory run, plan committed before any run ([plan](plan/claim-abuse-confirmatory.md)). One change from the run above: a model "
    "may flag only from text (the carrier's note, the customer's message, the claim counts) and from facts read off photos that code "
    "compared with the order. The vision model transcribes four things (address, date, signature, item shown) and writes no judgement "
    "of the picture. Code compares them with the order and the models receive only the verdicts (match, mismatch, unknown), never the "
    "transcription or the image. A fresh held-out set of 400 claims (280 text, 120 with a fictional image, half abusive) run once, "
    "development on the earlier 120-claim development split with the prompt as first written. Same rule: an arm may win only if it holds "
    "10% or fewer of honest customers; same 5% base-rate scoring. AI-generated photos are excluded, as before."
)


def prediction_lines(result):
    """The two clauses of the prediction recorded in the plan before the run, each with its counts from the saved run."""
    cases = result["cases"]
    honest_image = [c for c in cases if c["image_bytes"] and c["label"] == "honest"]
    held = sum(bool(result["flags"]["large"][c["id"]]) for c in honest_image)
    share = held / len(honest_image)
    whole = scoring.parts(
        cases,
        result["flags"]["large"],
        dict(zip([c["id"] for c in cases], result["costs"]["large"])),
        0.05,
    )
    rules = scoring.parts(
        cases,
        result["flags"]["rules"],
        dict(zip([c["id"] for c in cases], result["costs"]["rules"])),
        0.05,
    )
    image_ok = share <= 0.10
    payout_ok = whole["paid_out_eur"] < rules["paid_out_eur"]
    return [
        "Prediction recorded in the plan before the run, checked clause by clause:",
        "",
        f"- A model arm holds at most 10% of honest customers on the image claims too: **{'held' if image_ok else 'missed'}**. "
        f"The large model held {held} of {len(honest_image)} honest image claims ({share:.1%}); the small model held "
        f"{sum(bool(result['flags']['small'][c['id']]) for c in honest_image)} of {len(honest_image)}.",
        f"- The large model pays out less abuse than the rules arm: **{'held' if payout_ok else 'missed'}** "
        f"(€{whole['paid_out_eur']:,.0f} against €{rules['paid_out_eur']:,.0f} per 1,000 claims at 5% abusive).",
        f"- The rule that decides who may win applies to the whole set: the large model held {whole['held_share']:.1%} of honest customers.",
        "",
    ]


def confirmatory_section():
    result = evaluate("heldout", "v4")
    if result is None:
        return []
    dev = evaluate("dev", "v4")
    sentence = headline(result)
    parts = [
        "### Confirmatory run: facts read off photos, no impression of an image",
        "",
        V4_INTRO,
        "",
        f"#### Held-out, run once ({len(result['cases'])} claims, {sum(1 for c in result['cases'] if c['image_bytes'])} with an image)",
        "",
        *scale_table(result),
        "",
        "Per 1,000 claims at other abuse rates, € of abuse paid out:",
        "",
        *scale_sensitivity(result),
        "",
        "Text and image claims, the split named in the plan's prediction:",
        "",
        *scale_split(result),
        "",
        *prediction_lines(result),
        "By case type:",
        "",
        *scale_by_group(result, "heldout", "v4"),
        "",
        f"**{sentence}**"
        if sentence
        else "**No model arm held 10% or fewer of the honest customers, so none may win.**",
        "",
        "Known limitation: edited-label detection. Without a judgement of the picture, an edited label that shows another address looks "
        "to code like a genuine mismatch; only the metadata check separates them. Its cost is the row for the edited-label type above.",
        "",
    ]
    if dev is not None:
        parts += [
            f"#### Development ({len(dev['cases'])} claims)",
            "",
            *scale_table(dev),
            "",
        ]
    return parts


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
    v3 = scale_section()
    v4 = confirmatory_section()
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
        *v4,
        *v3,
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

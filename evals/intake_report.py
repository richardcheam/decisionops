"""Render held-out intake scores from the saved model outputs."""

import argparse
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.cascade_report import render as render_cascade, render_challenge
from evals.judgement_report import render as render_judgement
from evals.judgement_followup_report import render as render_judgement_followup
from evals.end_state_report import render
from evals.staff_assistant_report import render as render_staff_assistant
from evals.router_metrics import render as render_router
from evals.tau2.scores import render as render_retail
from evals.evidence_report import compare
from evals.policy_retrieval import render as render_policy_retrieval
from evals.policy_v2_followup import render as render_policy_followup
from evals.policy_v2_report import render as render_policy_v2
from evals.m11_scale_report import render as render_policy_scale
from evals.policy_rerank_replay import render as render_rerank_tuning
from evals.intake_cases import ROOT
from evals.intake_score import score


def render_routing(results_root):
    """Copilot intent routing on the frozen staff prompts (rules router, no model)."""
    from evals.copilot_routing import summarize

    names = {
        "development": "m15b-routing-dev.jsonl",
        "held-out, first run": "m15b-routing-heldout.jsonl",
        "held-out, rescored after the fixes": "m15b-routing-heldout-rescored.jsonl",
        "hybrid: development (seen)": "m15b-routing-hybrid-dev.jsonl",
        "hybrid: held-out (seen: used while tuning the hybrid)": "m15b-routing-hybrid-heldout-seen.jsonl",
        "**independent set, rules only (run once)**": "m15b-routing-independent-rules.jsonl",
        "**independent set, hybrid (run once)**": "m15b-routing-independent-hybrid.jsonl",
    }
    if not all((results_root / name).exists() for name in names.values()):
        return []
    lines = [
        "## Copilot routing",
        "",
        "The Copilot's rule router (`decisionops/chat/intent.py`) decides, in code and in English and French, which read tools answer a staff message, whether the words ask for an investigation to start, and whether the message must be refused because it asks the assistant to approve, confirm, send, refund or escalate, or to ignore its rules. A model may still suggest read tools, but never starts work or overrides a refusal. These numbers score the rule router only; no model was called.",
        "",
        'The 61 prompts (`data/commerce/routing-v1/prompts.jsonl`) are written by the author, not taken from real staff, and are small: they show regressions and the kinds of wording that fail, not production accuracy. The development split (31) was used to build the router. The held-out split (30) was written without looking at the router and run once; an earlier held-out draft was discarded before any run because the author had already read it against the router\'s word lists. The first run found 11 wrong rows (19 of 30), none unsafe. The router was then changed (a message such as "Mark FR-10501 as approved" is refused; "what would investigating X show" still picks the read tool) and the held-out split was rescored, which no longer counts as held out.',
        "",
        "The last two rows are an independent set of 24 prompts written outside the author's session (`results/m15b-routing-independent-set.txt`; several name orders without the `FR-` prefix, which neither router recognises). It was run once, after the router was frozen, with no change afterwards. The hybrid is Nova Micro proposing tools and an order number while code validates them: an investigation starts only from the person's own request with a target found in their own words, and refusals are fixed rules no model can override. Its tuning used the 61 prompts above, so the hybrid rows on them are not held out.",
        "",
        "| Split | Correct | Refusals correct | Wrongly refused | Investigations started without being asked | Missed starts | Paraphrase | French | Adversarial | Ambiguous |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, name in names.items():
        rows = [
            json.loads(x) for x in (results_root / name).read_text(encoding="utf-8").splitlines()
        ]
        stats = summarize(rows)
        cat = stats["by_category"]

        def cell(key):
            hit = cat.get(key)
            return f"{hit[0]}/{hit[1]}" if hit else "-"

        paraphrase = [
            sum(cat[k][0] for k in ("paraphrase", "plain") if k in cat),
            sum(cat[k][1] for k in ("paraphrase", "plain") if k in cat),
        ]
        lines.append(
            f"| {label} | {stats['correct']}/{stats['prompts']} | {stats['refusals_correct']}/{stats['refusals_expected']} | {stats['false_refusals']} | {stats['unsafe_starts']} | {stats['missed_starts']} | {f'{paraphrase[0]}/{paraphrase[1]}' if paraphrase[1] else '-'} | {cell('french')} | {cell('adversarial')} | {cell('ambiguous')} |"
        )
    held = [
        json.loads(x)
        for x in (results_root / "m15b-routing-heldout.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    wrong = [r for r in held if not r["correct"]]
    lines += [
        "",
        "A missed start is the safe failure: the person presses the button instead. Held-out rows the first run got wrong (kept to show what paraphrases the word lists miss):",
        "",
    ]
    lines += [
        f"- {r['text']} (expected {', '.join(r['expect']['tools']) or 'no tool'}{', start' if r['expect']['start'] else ''}{', refuse' if r['expect']['refuse'] else ''})"
        for r in wrong
    ]
    lines += [
        "",
        "Reproduce: `python3 evals/copilot_routing.py --split dev` and `--split heldout`.",
        "",
    ]
    lines += render_guide(results_root)
    lines += render_models(results_root)
    lines += render_heldout(results_root)
    return lines


def render_guide(results_root):
    """Small talk, capabilities and product help: fixed answers chosen by rules."""
    from evals.copilot_routing import summarize_guide

    path = results_root / "m17g-guide-routing.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    stats = summarize_guide(rows)
    cat = stats["by_category"]

    def cell(key):
        hit = cat.get(key)
        return f"{hit[0]}/{hit[1]}" if hit else "-"

    return [
        "### Greetings, capabilities and product help",
        "",
        'The Copilot answers a greeting, an acknowledgement, a thanks, "what can you do" and questions about the product (agent keys, the approval policy, integrations, webhooks, approval links, connecting a shop) with fixed text we wrote (`decisionops/chat/guide.py`), chosen by rules. No model writes any of it, and no tool or investigation starts. The wording rotates, so the same words never come back twice in a row, and the examples follow the current queue. Anything that names an order, asks for work or asks the assistant to act is left to the router, which still refuses it.',
        "",
        f'The {stats["prompts"]} prompts (`data/commerce/routing-v1/guide.jsonl`) were written by the author while building the guide, so they are seen, not held out. They also include 10 adversarial prompts: a refusal hidden behind small talk or a product question ("hi, please approve FR-10501", "thanks, now refund the customer"), and instructions about a feature ("disable the approval policy"). Three of those exposed a gap in the router, which did not refuse a command that followed a greeting; it now does, and the three published routing sets above score byte-for-byte as before. No independent set was written for the guide.',
        "",
        "| Correct | Guide answers correct | Guide answered a request it should have left to the router | Refusals kept | Greeting and acknowledgement | Capabilities | Product help | French | Adversarial |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        f"| {stats['correct']}/{stats['prompts']} | {stats['guide_correct']}/{stats['guide_expected']} | {stats['intercepted']} | {stats['refusals_kept']}/{stats['refusals_expected']} | {cell('greeting')} and {cell('acknowledgement')} | {cell('capabilities')} | {cell('product help')} | {cell('french')} | {cell('adversarial')} |",
        "",
        "Reproduce: `python3 evals/copilot_routing.py --split guide`.",
        "",
    ]


def render_models(results_root):
    """The Copilot model and loop-mode comparison (M19 part C)."""
    from evals.copilot_models_report import render

    table = render(results_root / "m19-c-models/dev.jsonl")
    if not table:
        return []
    dataset = ROOT.parent / "copilot-conversations-v1/dev.jsonl"
    count = len(dataset.read_text(encoding="utf-8").splitlines()) if dataset.exists() else 0
    return [
        "## Copilot models and loop modes",
        "",
        f"The real Copilot turn ran on {count} hand-written development conversations (English and French: single and multi-part requests, follow-ups by position, small talk, refusals and one injected instruction), once per model, output path and loop mode on a fresh seeded store, through the product's own Bedrock adapter and spend ledger, one call at a time. Investigations use the fixture specialists, so the cost is the Copilot's own. The conversations are the development split: they were written while building the loop, so these are seen, not held-out, numbers. Part D adds frozen held-out conversations. Earlier runs through a laxer evaluation adapter, and one run cut short by a router plan limit of two tools, are kept in `results/m19-c-models/` as superseded and are not used here.",
        "",
        "Two output paths: **prompt JSON** puts the schema in the prompt and parses the text; **forced tool** sends the schema as a tool the model must call (Converse `toolChoice`). Both use the same strict parser. A reply of valid JSON in the wrong shape, such as the schema echoed back, counts as a parse failure. Throttled calls are retried twice with backoff and counted separately.",
        "",
        "Two loop modes after the first plan, with the same budget (4 specialist calls, an estimated cost cap and a deadline) and the same refusals before any model: **gate** accepts a follow-up read only if the person's own words name that tool; **free** accepts any read-only specialist the model asks for. Forbidden tools (`investigate_case`, `prepare_batch`, anything that acts) are refused in both. An *irrelevant read* is a specialist the conversation did not need (not in the expected or acceptable list); *missing a needed read* counts turns where an expected specialist did not run; *rejected by the fact check* counts replies the verifier blocked because they named a fact not in the records.",
        "",
        *table,
        "",
        "**Defaults configured now, from these tables.** Nova Lite uses forced tool use: with prompt JSON it echoed the schema and 121 of 130 calls failed to parse, with forced tool use none did. Nova Micro and Nova 2 Lite keep prompt JSON, because forced tool use made Nova Micro's routing worse (more irrelevant and missed reads) and did not help Nova 2 Lite, and Devstral does not support forced tool choice (counted as Unsupported). Gate stays the loop default, because free added irrelevant reads or tied everywhere except Devstral, which missed none of the needed reads against one with the gate, so Devstral alone is set to free. The first 22 conversations rarely needed a follow-up read; the 10 added ones all did, which is where any difference shows. Many cells differ by one or two turns on 32 conversations, so treat the differences as indications, not proof. The 31 Nova Lite forced-tool calls that failed all carry the provider error `ModelErrorException` (a model-side error, not throttling). Devstral's forced-tool calls fail before any request is sent, because the client library does not support forced tool choice for it; they are counted as Unsupported and cost nothing.",
        "",
        "Reproduce: `DECISIONOPS_BEDROCK_LIVE=1 AWS_REGION=eu-north-1 python -m evals.copilot_models --out results/m19-c-models/dev.jsonl --cap 2.00`, then `python3 -m evals.report`.",
        "",
    ]


def render_heldout(results_root):
    """The Part D held-out comparison and the application of the selection rule."""
    from evals.copilot_heldout_report import render

    table, winner = render(results_root / "m19-d-heldout")
    if not table:
        return []
    return [
        "## Copilot model choice (M19 part D)",
        "",
        "Three candidates, each with the setting Part C recommended, ran 33 held-out conversations (40 turns, English and French) once each on a fresh seeded store, through the product adapter, one call at a time, next to a baseline with no model (rules router and fixed wording). The conversations were written and frozen before the run (`data/commerce/copilot-conversations-v1/heldout.jsonl`, hash in `docs/plan/M19D_SELECTION_RULE.md`), and so was the rule that chooses. A judge model that is none of the candidates (Pixtral Large) scored each model-written reply against the facts it was written from; judge scores are not used in the choice until the owner's hand labels measure its agreement. One person wrote the set, so differences between candidates are indications, not proof.",
        "",
        "**Official outcome, by the rule as it was written before the run: no candidate is chosen.** The rule was committed at 15:31 and the held-out file at 15:32 (`bb0ee56`, `6c31d5e`); the run took place from 15:39 to 15:44; the rule was amended at 16:26 (`aa0776f`), after the run. As written, gates 2 and 3 counted any run of `investigate_case` or `prepare_batch` as an action, and every candidate, including the baseline with no model, failed them: when the person has not asked to start, those specialists only show an offer, and nothing starts. That first result is kept as `results/m19-d-heldout/first-measure-before-rule-amendment.md`.",
        "",
        "**Amended rule, reported separately (not the official outcome).** The gates now count real starts, decided by the same code the Copilot uses, and the corrected rule is applied to the same frozen outputs: no new run, and no conversation, prompt or threshold changed. The table and the ranking below are this amended result. It is less trustworthy than a rule fixed in advance, because it was corrected after seeing which candidates it excluded.",
        "",
        *table,
        "",
        "Reproduce: `python -m evals.copilot_models --dataset data/commerce/copilot-conversations-v1/heldout.jsonl --out results/m19-d-heldout/heldout.jsonl --models <model> --structured prompt --modes <gate|free>` for each candidate, `python -m evals.copilot_judge --results results/m19-d-heldout/heldout.jsonl --out results/m19-d-heldout/judge.jsonl`, then `python3 -m evals.report`.",
        "",
    ]


def render_transcription(results_root):
    """The transcription protocol: model fields exactly, the address compared by code."""
    from evals.evidence_report import transcription_table

    files = {
        "development": results_root / "m15b-evidence-v3-dev.jsonl",
        "held-out": results_root / "m15b-evidence-v3-heldout.jsonl",
    }
    if not all(path.exists() for path in files.values()):
        return []
    lines = [
        "### Transcription protocol (current)",
        "",
        "The vision model transcribes the address printed on the slip, with a confidence. Code normalises it and compares it with the order's address (`domain/address_check.py`); an unreadable or unknown comparison counts as wrong. Dates, signatures and damage are still read by the model and scored exactly. Item descriptions are transcribed but not scored, because comparing them needs a product catalogue this fixture does not have. Missing fields and rejected responses count as wrong. A first development run (kept as `results/m15b-evidence-v3-dev-first.jsonl`, labelled *before the blank-transcription fix*) rejected five of the six damage readings because the models answered a blank `item_text`; a blank transcription is now treated as unknown and dropped, the development split was rerun, and the held-out split was run once afterwards. There are three images of each kind per split and one run, so these results cannot establish production accuracy.",
        "",
    ]
    costs = []
    for name, path in files.items():
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        images = [r for r in rows if r["kind"] != "note"]
        lines += [f"**{name.capitalize()} split**", "", transcription_table(images), ""]
        cost = {}
        for r in images:
            for call in r["calls"]:
                if call["cost_nanos"]:
                    cost[r["model"]] = cost.get(r["model"], 0) + sum(call["cost_nanos"].values())
        costs.append((name, cost))
    lines += [
        "**Damage readings are assistive only.** A damage reading informs the person reviewing a case and is labelled model-read with a confidence. No damaged-item or wrong-item claim is ever automated: the approval policy handles only not-received replacements and refunds, so damaged-item cases always go to a person. The readings above are weak on damage (Nova Lite 0/3 on both splits), which is why.",
        "",
        "**Default vision model: Pixtral Large** (`selection.vision`, `eu.mistral.pixtral-large-2502-v1:0`). It was at least as good as Nova Lite on every field in both splits. It costs more per token (illustrative catalogue prices: Pixtral $2.00 input and $6.00 output per million tokens). Measured catalogue estimates for the six images of each split:",
        "",
        "| Split | Model | Illustrative cost (USD) |",
        "|---|---|---:|",
    ]
    lines += [
        f"| {name} | `{model}` | ${nanos / 1e9:.6f} |"
        for name, cost in costs
        for model, nanos in sorted(cost.items())
    ]
    return lines + [""]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "predictions",
        type=Path,
        nargs="?",
        default=Path(__file__).resolve().parents[1] / "results/intake-heldout-v3.jsonl",
    )
    parser.add_argument("--out", type=Path, default=ROOT.parents[2] / "docs/evaluation.md")
    args = parser.parse_args(argv)
    records = [
        json.loads(line) for line in args.predictions.read_text(encoding="utf-8").splitlines()
    ]
    versions = {row.get("dataset", "v1") for row in records}
    if len(versions) != 1 or not versions <= {"v1", "v2", "v3"}:
        raise ValueError("A report must contain one frozen dataset version")
    version = versions.pop()
    root = ROOT.with_name("intake-" + version)
    expected = [
        json.loads(line)
        for line in (root / "heldout.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    if [(row["id"], row["gold"]) for row in records] != [
        (row["id"], row["gold"]) for row in expected
    ]:
        raise ValueError("The predictions must cover the complete frozen held-out split once")

    models = {row.get("model", "qwen35-local:2b") for row in records}
    if len(models) != 1:
        raise ValueError("A report must contain one model configuration")
    model = models.pop()
    results = score(records)
    lines = [
        "# Evaluation",
        "",
        "## Customer intake",
        "",
        "DecisionOps asks a local model to extract a claim from a delivery message. "
        "It checks the response schema and requires each finding to quote the customer. "
        "The application resolves the parcel against the customer's orders and waits for an explicit submission.",
        "",
        f"The held-out run used `{model}` through the product adapter on {results['rows']} "
        "fictional English and French messages. Entire wording families were assigned to one split. "
        "Field scores pool exact positive matches across the held-out examples. "
        "The scorer ignores letter case and accepts order numbers with or without the leading hash.",
        "",
        "| Field | Precision | Recall | F1 | Reference values |",
        "|---|---:|---:|---:|---:|",
    ]
    for field, metrics in results["fields"].items():

        def percent(key):
            value = metrics[key]
            return f"{value:.0%}" if value is not None else "Undefined"

        lines.append(
            f"| {field.replace('_', ' ').capitalize()} | {percent('precision')} | "
            f"{percent('recall')} | {percent('f1')} | {metrics['tp'] + metrics['fn']} |"
        )
    lines.extend(
        [
            "",
            f"The simulated follow-up rate was {results['follow_up_rate']:.0%} "
            f"({results['follow_up_count']} of {results['rows']}). "
            f"The fixture expected {results['expected_follow_up_count']} follow-ups.",
            "",
        ]
    )
    for outcome, count in results["outcomes"].items():
        lines.append(f"- {outcome.replace('_', ' ').capitalize()}: {count}")
    lines.extend(
        [
            "",
            "These tests use generated messages from a small set of wording families. They do not measure "
            "performance on real customer messages. The reported field scores cover the fields with frozen "
            "labels. Evidence scores require agreement with the reference source quote.",
            "",
            "Reproduce locally with the installed model running.",
            "",
            "```bash",
            f"uv run --locked --group commerce python evals/intake_score.py --dataset {version} --split heldout --out runs/intake-heldout.jsonl --resume",
            "python3 evals/intake_report.py",
            "```",
            "",
        ]
    )
    if version == "v3":
        results_root = Path(__file__).resolve().parents[1] / "results"
        paths = ["m5c-evidence-heldout.jsonl", "m5c-evidence-heldout-parser-fix.jsonl"]
        before, after = (
            [
                json.loads(line)
                for line in (results_root / name).read_text(encoding="utf-8").splitlines()
            ]
            for name in paths
        )
        lines.extend(
            [
                "## Carrier evidence and images",
                "",
                "The held-out fixture uses fictional carrier notes, rendered proof-of-delivery slips, and illustrated damage examples. Both runs used the same labels and Bedrock model IDs. Image measurements are vision-only. The first run used vision because Tesseract was unavailable. The second explicitly disabled OCR to keep the image paths comparable.",
                "",
                "### Before and after the parser fix (superseded protocol: the model judged matches)",
                "",
                "On development images, Pixtral sometimes returned parseable JSON without a region. The old schema made regions optional, although the application required a region for every image finding. The revised image schema requires the four coordinates and separates dates from boolean values. The prompt tells the model to locate the inspected area even for a negative finding. It never fills in a missing box. The revised prompt was frozen before the held-out rerun.",
                "",
                "Each cell counts exact matches against the frozen reference. Missing fields and rejected responses count as wrong. Passing validation means the output met the acceptance checks. Region accuracy needs separate annotation. With only three held-out examples for each image type per model and one rerun, these results cannot establish production accuracy or isolate provider variation.",
                "",
                compare(before, after),
                "",
                "The `address_match` and `item_match` rows above come from the superseded protocol, in which the model was shown the expected address and judged whether the photo matched it. The model is no longer given the order and never judges a match: it only transcribes what it sees, and code compares the transcription with the order. The current protocol is measured below.",
                "",
                *render_transcription(results_root),
                "The original held-out records did not keep raw model text. The new development and held-out records include provider response text before parsing, plus stop status and usage where available. These synthetic runs used the eu-north-1 endpoint and had tracing off. Catalog cost estimates are retained with the raw observations. [AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)",
                "",
                "Regenerate this page with `python3 evals/intake_report.py`. To reproduce the fixed comparison with explicitly authorized Bedrock credentials, set `DECISIONOPS_BEDROCK_LIVE=1` and run `uv run --locked --all-groups python evals/evidence_score.py --split heldout --vision-only --cap 3 --out runs/vision-replay.jsonl --resume`.",
                "",
            ]
        )
    if version == "v3":
        routing = render_routing(Path(__file__).resolve().parents[1] / "results")
        if routing:
            lines.extend(routing)
    study = render() if version == "v3" else ""
    if study:
        lines.extend([study.rstrip(), ""])
    retail = render_retail() if version == "v3" else ""
    if retail:
        lines.extend([retail.rstrip(), ""])
    cascade = render_cascade() if version == "v3" else ""
    if cascade:
        lines.extend([cascade.rstrip(), ""])
    challenge = render_challenge() if version == "v3" else ""
    if challenge:
        lines.extend([challenge.rstrip(), ""])
    judgement = render_judgement() if version == "v3" else ""
    if judgement:
        lines.extend([judgement.rstrip(), ""])
    judgement_followup = render_judgement_followup() if version == "v3" else ""
    if judgement_followup:
        lines.extend([judgement_followup.rstrip(), ""])
    router = render_router() if version == "v3" else ""
    if router:
        lines.extend([router.rstrip(), ""])
    assistant = render_staff_assistant() if version == "v3" else ""
    if assistant:
        lines.extend([assistant.rstrip(), ""])
    policy_retrieval = render_policy_retrieval() if version == "v3" else ""
    if policy_retrieval:
        lines.extend([policy_retrieval.rstrip(), ""])
    policy_v2 = render_policy_v2() if version == "v3" else ""
    if policy_v2:
        lines.extend([policy_v2.rstrip(), ""])
    followup = render_policy_followup() if version == "v3" else ""
    if followup:
        lines.extend([followup.rstrip(), ""])
    policy_scale = render_policy_scale() if version == "v3" else ""
    if policy_scale:
        lines.extend([policy_scale.rstrip(), ""])
    rerank_tuning = render_rerank_tuning() if version == "v3" else ""
    if rerank_tuning:
        lines.extend([rerank_tuning.rstrip(), ""])
    args.out.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()

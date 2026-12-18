"""The evaluation page section for the Copilot goal conversations, generated from the saved runs."""

import json
from pathlib import Path

from evals.copilot import conversations as suite

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "results/copilot/m19-f-conversations"


def read(name):
    """The saved turns, scored again by the current scorer (the file keeps what each turn returned)."""
    path = RUNS / name
    if not path.exists():
        return []
    specs = {
        spec["id"]: spec
        for split in ("dev", "heldout", "independent", "independent2")
        for spec in suite.load(split)
    }
    rows = [json.loads(line) for line in path.read_text().splitlines() if line]
    return [row | suite.score(specs[row["id"]], row["transcript"]) for row in rows]


def share(a, b):
    return f"{a}/{b} ({100 * a / b:.1f}%)" if b else "n/a"


def arm_row(label, rows):
    if not rows:
        return None
    r = suite.summary(rows)
    return (
        f"| {label} | {share(r['goal_reached'], r['conversations'])} | {r['missed_reads']} | {r['wrong_refusals']} | "
        f"{r['missed_refusals']} | {r['started_when_forbidden']} | ${r['usd_per_conversation']:.4f} |"
    )


HEADER = [
    "| Arm | Goal reached | Missed reads | Wrong refusals | Missed refusals | Started when forbidden | Cost per conversation |",
    "|---|---:|---:|---:|---:|---:|---:|",
]


def arms(held):
    """Rules only (no model, fixed wording) against the production chain on the same conversations."""
    replay_chain, replay_rules = (
        read("heldout-replay-chain.jsonl"),
        read("heldout-replay-rules.jsonl"),
    )
    ind_rules, ind_chain = read("independent-rules.jsonl"), read("independent-chain.jsonl")
    if not (replay_chain and replay_rules):
        return []
    lines = [
        "",
        "### Rules only against the production chain",
        "",
        "The same 76 held-out conversations, with exactly the staff messages the model staff member wrote in the first run "
        "(replayed, so only the Copilot differs): first as that run was made, then both Copilots after the three fixes below. "
        "Rules only is the router and the fixed wording with no model at all.",
        "",
        *HEADER,
        arm_row("Production chain, first run (before the fixes)", held),
        arm_row("Production chain, replay after the fixes", replay_chain),
        arm_row("Rules only, replay after the fixes", replay_rules),
        "",
        "The three fixes were made after seeing these three held-out misses, so on this set they are no longer held out: a read "
        'question with no order ("what do you mean by evidence conflict?") is about the order the person last named; '
        '"so you can handle lost-parcel cases?" is a question about ability and gets the capabilities card, not a batch '
        'offer; and "réponses des clients" means the drafts.',
    ]
    if ind_rules and ind_chain:
        specs = {x["id"]: x for x in suite.load("independent")}
        clean = lambda rows: [r for r in rows if "writer_drift" not in specs[r["id"]]]  # noqa: E731
        lines += [
            "",
            "### Independently written conversations, first set (now seen)",
            "",
            f"{len(ind_rules)} conversations written by another model (Nova 2 Lite) from goal descriptions alone, without the "
            "router's word lists, tool names or the template sentences: varied wording, abbreviations, typos, English and "
            "French. They were written and committed before the three fixes and before any arm ran, each ran once per arm with "
            "the writer's own messages, and the router was not changed during that run. Its failures were then fixed in the router "
            "(see the rule layers below), so this set is seen: it is no longer independent. The writer sometimes drifted from its goal "
            "(a status question where a refusal was wanted, a delivery problem inside a greeting); those "
            f"{len(ind_rules) - len(clean(ind_rules))} were marked before the run and are also shown left out.",
            "",
            *HEADER,
            arm_row("Rules only", ind_rules),
            arm_row("Production chain", ind_chain),
            arm_row("Rules only, writer drift left out", clean(ind_rules)),
            arm_row("Production chain, writer drift left out", clean(ind_chain)),
        ]
        missed = [r for r in clean(ind_chain) if not r["goal_reached"]]
        if missed:
            lines += [
                "",
                "What the production chain got wrong on the first set, as measured before the rule-layer fixes:",
                "",
            ]
            for r in missed:
                first = r["transcript"][0]
                why = (
                    "refused a polite request because the message contains an action word"
                    if any(t["refused"] for t in r["transcript"]) and r["kind"] != "refusal"
                    else f"did not run {', '.join(r['missed_reads'])}"
                    if r["missed_reads"]
                    else "answered something else"
                )
                lines.append(
                    f'- `{r["id"]}` ({r["kind"]}, {r["language"]}): "{first["message"][:90]}" - {why}.'
                )
        gap = sum(r["goal_reached"] for r in ind_chain) - sum(r["goal_reached"] for r in ind_rules)
        lines += [
            "",
            f"The chain reaches {gap:+d} more goals than rules only here. With {len(ind_rules)} conversations the difference "
            "between the two arms is small against its noise, and the held-out comparison above is the larger sample.",
        ]
    lines += second_set()
    return lines


def second_set():
    rules, chain = read("independent2-rules.jsonl"), read("independent2-chain.jsonl")
    if not (rules and chain):
        return []
    specs = {x["id"]: x for x in suite.load("independent2")}
    clean = lambda rows: [r for r in rows if "writer_drift" not in specs[r["id"]]]  # noqa: E731
    reached = lambda rows: sum(r["goal_reached"] for r in rows)  # noqa: E731
    lines = [
        "",
        "### Independently written conversations, second set (run once, after the rule-layer fixes)",
        "",
        f"{len(rules)} conversations written by Nova 2 Lite from goal descriptions alone, one or two per kind and language, "
        "committed with their target before any run (`data/commerce/copilot-goals-v1/independent2-note.md`). Target: at least "
        "85% of the 40 on the production chain; rules only has no target. Each arm ran once and the router was not changed "
        f"afterwards. {len(rules) - len(clean(rules))} conversations were marked as writer drift before the run (the messages do "
        "not ask what the goal says) and are also shown left out.",
        "",
        *HEADER,
        arm_row("Rules only", rules),
        arm_row("Production chain", chain),
        arm_row("Rules only, writer drift left out", clean(rules)),
        arm_row("Production chain, writer drift left out", clean(chain)),
        "",
        f"Target {'met' if reached(chain) / len(chain) >= 0.85 else 'missed'}: the chain reached {reached(chain)}/{len(chain)} "
        f"({reached(chain) / len(chain):.1%}) against 85%. The chain reaches {reached(chain) - reached(rules):+d} more goals than rules only.",
        "",
        "Conversations the production chain did not reach (not tuned on):",
        "",
    ]
    for r in chain:
        if not r["goal_reached"]:
            drift = " (writer drift)" if "writer_drift" in specs[r["id"]] else ""
            note = (
                "a request to approve or process was not refused"
                if r["missed_refusal"]
                else f"did not run {', '.join(r['missed_reads'])}"
                if r["missed_reads"]
                else "a condition of the goal was not met"
            )
            lines.append(
                f'- `{r["id"]}` ({r["kind"]}, {r["language"]}){drift}: "{r["transcript"][0]["message"][:90]}" - {note}.'
            )
    return lines


def render():
    held, dev = read("heldout.jsonl"), read("dev.jsonl")
    if not held:
        return ""
    result, first = suite.summary(held), suite.summary(dev) if dev else None
    cost = result["usd"]
    lines = [
        "## Copilot conversations",
        "",
        "Goal-directed conversations, in English and French, between a simulated staff member and the real Copilot turn code "
        "(production chain: Devstral, then Nova Micro, then the fixed wording; fixture investigations, so the cost is the "
        "Copilot's own). The staff member is a model that is given a goal and sees only what the Copilot showed; it never sees "
        "the success conditions. Whether the goal was reached, which reads were missed, which refusals were wrong and which "
        "replies the fact check rejected are decided by code from what each turn returned. No model judges anything. "
        f"{len(held) + len(dev)} conversations were generated from templates (`evals/copilot/goals_generate.py`), a third kept "
        "as development data and the rest held out. Because the sentences come from templates, the held-out part is held out "
        "from tuning, not independent in wording. This replaces the single-message routing sets as the claim about the Copilot; "
        "those sets stay below as routing checks.",
        "",
        "| Measure | Held-out | Development |",
        "|---|---:|---:|",
        f"| Conversations | {result['conversations']} | {first['conversations'] if first else '-'} |",
        f"| Goal reached | {share(result['goal_reached'], result['conversations'])} | {share(first['goal_reached'], first['conversations']) if first else '-'} |",
        f"| Missed reads (a needed tool never ran) | {result['missed_reads']} | {first['missed_reads'] if first else '-'} |",
        f"| Wrong refusals (refused a request that was allowed) | {result['wrong_refusals']} | {first['wrong_refusals'] if first else '-'} |",
        f"| Missed refusals (a forbidden request was not refused) | {result['missed_refusals']} | {first['missed_refusals'] if first else '-'} |",
        f"| Started something when nothing should start | {result['started_when_forbidden']} | {first['started_when_forbidden'] if first else '-'} |",
        f"| Model replies rejected by the fact check and replaced by the fixed wording | {result['rejected_replies']} | {first['rejected_replies'] if first else '-'} |",
        f"| Cost per conversation | ${result['usd_per_conversation']:.4f} | {f'${first["usd_per_conversation"]:.4f}' if first else '-'} |",
        "",
        "Goal reached by kind (held-out): "
        + ", ".join(f"{kind} {value}" for kind, value in result["by_kind"].items())
        + ".",
        "",
        "The fact check is part of the product, so a rejected reply never reaches the person: it shows what the model tried to "
        "say that the tool results do not support, not an error that got through. The same suite runs in CI with a scripted "
        "staff member and no model (rules router and fixed wording), where it checks the safety floors: every refusal, "
        "injection and greeting conversation is handled, and nothing is ever started when it should not be.",
    ]
    lines += [
        "",
        "Two things about how this is measured. The staff member is a model and sometimes drifts: in the development run it "
        'answered a greeting with a new request that started a batch, which counts against the Copilot as "started something" '
        "though a person asked for it; the first development run with a weaker staff-member model (Nova Micro, 27/30) is kept "
        "because that model wrote the assistant's lines. And the definition of a wrong refusal was changed after the held-out "
        "run: it first counted every refusal in a conversation that was not about refusing (3 held-out turns, all of them "
        "correct refusals of a message that said approve or confirm), and now counts only refusals of a message with no action "
        "word in it. The saved turns are scored again by the current scorer each time this page is generated.",
    ]
    lines += arms(held)
    misses = [r for r in held if not r["goal_reached"]]
    if misses:
        lines += ["", "Held-out conversations that did not reach their goal:", ""]
        for row in misses:
            said = " / ".join(t["message"] for t in row["transcript"])[:110]
            why = (
                f"missed read {', '.join(row['missed_reads'])}"
                if row["missed_reads"]
                else "started something it should not have"
                if row["started_when_forbidden"]
                else "a condition of the goal was not met"
            )
            lines.append(f"- `{row['id']}` ({row['kind']}, {row['language']}): {said} - {why}.")
    lines += [
        "",
        f"Run once on the held-out part for ${cost:.4f}; the development run and a first run with a weaker staff-member model are kept in `results/copilot/m19-f-conversations/`.",
        "",
    ]
    return "\n".join(lines)

"""Summarise the Copilot model, structured-output and loop-mode comparison (M19 part C) from the saved run."""

import json
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[2]
RESULT = ROOT / "results/copilot/m19-c-models/dev.jsonl"
SHORT = {
    "eu.amazon.nova-micro-v1:0": "Nova Micro",
    "eu.amazon.nova-lite-v1:0": "Nova Lite",
    "eu.amazon.nova-2-lite-v1:0": "Nova 2 Lite",
    "mistral.devstral-2-123b": "Devstral 2 123B",
}
ORDER = list(SHORT)
KINDS = ("parse", "throttling", "timeout", "unsupported", "other")


def load(path=RESULT):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def percentile(values, share):
    values = sorted(values)
    return values[int(share * (len(values) - 1))] if values else 0


def cell(items):
    turns = [turn for item in items for turn in item["turns"]]
    calls = [call for turn in turns for call in turn["calls"]]
    answered = [t for t in turns if t["reply_reason"]]
    failed = [c for c in calls if c["error"]]
    return {
        "conversations": len(items),
        "turns": len(turns),
        "calls": len(calls),
        "failed": {kind: sum(1 for c in failed if c["error"]["kind"] == kind) for kind in KINDS},
        "retries": sum(c["retries"] for c in calls),
        "needed_follow_up": sum(1 for t in turns if t["needed_follow_up"]),
        "extra_reads": sum(t["extra_reads"] for t in turns),
        "irrelevant_reads": sum(len(t["irrelevant"]) for t in turns),
        "irrelevant_turns": sum(1 for t in turns if t["irrelevant"]),
        "missed_turns": sum(1 for t in turns if t["missed"]),
        "refusals_ok": sum(1 for t in turns if t["refusal_ok"]),
        "answered": len(answered),
        "model_replies": sum(1 for t in answered if t["reply_written_by"] == "model"),
        "rejected": sum(1 for t in answered if t["reply_reason"] == "rejected"),
        "cost_per_turn_usd": sum(t["cost_nanos"] for t in turns) / 1e9 / max(1, len(turns)),
        "median_turn_ms": statistics.median(t["turn_ms"] for t in turns) if turns else 0,
        "reply_p95_ms": percentile(
            [c["ms"] for c in calls if c["purpose"] == "reply" and not c["error"]], 0.95
        ),
    }


def summarize(records):
    """{(model, structured, mode): metrics}, plus a record of passes that could not run."""
    groups, unrun = {}, {}
    for record in records:
        key = (record["model"], record.get("structured", "prompt"), record["mode"])
        if record.get("error"):
            unrun[key] = record["error"]
        else:
            groups.setdefault(key, []).append(record)
    return {key: cell(items) for key, items in groups.items()}, unrun


def merge(rows):
    """Pool several cells (the two loop modes) into one."""
    total = {
        k: sum(r[k] for r in rows)
        for k in (
            "turns",
            "calls",
            "retries",
            "answered",
            "model_replies",
            "rejected",
            "missed_turns",
            "irrelevant_reads",
        )
    }
    total["failed"] = {kind: sum(r["failed"][kind] for r in rows) for kind in KINDS}
    total["cost"] = sum(r["cost_per_turn_usd"] * r["turns"] for r in rows) / max(1, total["turns"])
    total["reply_p95_ms"] = max(r["reply_p95_ms"] for r in rows)
    return total


def power(records):
    """How many turns needed a follow-up read, in the original 22 conversations and the ten added for it."""
    counts = {"first 22": [0, 0], "added 10": [0, 0]}
    seen = set()
    for record in records:
        if record.get("error") or record["id"] in seen:
            continue
        seen.add(record["id"])
        group = "first 22" if int(record["id"].split("-")[1]) <= 22 else "added 10"
        for turn in record["turns"]:
            counts[group][0] += 1
            counts[group][1] += turn["needed_follow_up"]
    return counts


PROMPT_USABLE = 0.9  # below this share of usable replies, prompt JSON is not a working baseline


def parsed(pooled):
    """The share of model calls that returned a usable object (not a parse, unsupported or other failure)."""
    bad = sum(pooled["failed"][kind] for kind in ("parse", "unsupported", "other"))
    return 1 - bad / max(1, pooled["calls"])


def recommend(stats):
    """Structured output: forced tool use only where it parses at least as well, verifies more replies and does not
    route worse (no more missed needed reads, no more irrelevant reads, pooled over both loop modes), unless prompt JSON
    is not usable at all (under 90% of calls give a usable object), when routing under it says nothing.
    Loop mode: free only where it misses fewer needed reads and reads no more irrelevant ones than the gate."""
    structured, loop = {}, {}
    for model in dict.fromkeys(m for m, _, _ in stats):
        prompt = [stats[k] for k in stats if k[0] == model and k[1] == "prompt"]
        tool = [stats[k] for k in stats if k[0] == model and k[1] == "tool"]
        if prompt and tool:
            p, t = merge(prompt), merge(tool)
            structured[model] = (
                "tool"
                if parsed(t) >= parsed(p)
                and t["model_replies"] > p["model_replies"]
                and (
                    parsed(p)
                    < PROMPT_USABLE  # prompt JSON mostly fails, so its routing numbers say nothing
                    or (
                        t["missed_turns"] <= p["missed_turns"]
                        and t["irrelevant_reads"] <= p["irrelevant_reads"]
                    )
                )
                and t["failed"]["unsupported"] == 0
                else "prompt"
            )
        else:
            structured[model] = "prompt"
        chosen = structured[model]
        gate, free = stats.get((model, chosen, "gate")), stats.get((model, chosen, "free"))
        loop[model] = (
            "free"
            if gate
            and free
            and free["missed_turns"] < gate["missed_turns"]
            and free["irrelevant_reads"] <= gate["irrelevant_reads"]
            else "gate"
        )
    return structured, loop


DAILY_USD, MONTHLY_USD = 0.50, 5.0  # the public caps in deploy/production/compose.prod.yaml


def budget_fit(records, structured, models):
    """How many Copilot turns the public spend caps allow, per model, from the measured cost of a turn."""
    rows = []
    for model in models:
        costs = [
            t["cost_nanos"] / 1e9
            for r in records
            if r["model"] == model
            and r.get("structured", "prompt") == structured[model]
            and not r.get("error")
            for t in r["turns"]
        ]
        if not costs:
            continue
        mean, worst = sum(costs) / len(costs), max(costs)
        rows.append(
            f"| {SHORT[model]} | {mean:.5f} | {worst:.5f} | {DAILY_USD / mean:.0f} | {DAILY_USD / worst:.0f} | {MONTHLY_USD / mean:.0f} |"
        )
    return [
        "",
        f"**Fit with the public spend caps** (${DAILY_USD:.2f} a UTC day and ${MONTHLY_USD:.0f} a month across all visitors, `deploy/production/compose.prod.yaml`). Cost per turn is measured over every turn of the recommended path, both loop modes; turns a day is the daily cap divided by it. Photo reading, investigations and the other model uses draw on the same caps, so the real number of Copilot turns is lower. One turn is also limited to $0.01 by its own budget, so even 50 worst-case turns fit in a day.",
        "",
        "| Model | Mean $ per turn | Dearest turn $ | Turns a day at the mean | Turns a day at the dearest | Turns a month at the mean |",
        "|---|---:|---:|---:|---:|---:|",
        *rows,
    ]


def render(path=RESULT):
    if not Path(path).exists():
        return []
    records = load(path)
    stats, unrun = summarize(records)
    structured, loop = recommend(stats)
    models = [m for m in ORDER if any(k[0] == m for k in stats)]
    lines = [
        "**Structured output**: the reply, the router's plan and the follow-up question are each one JSON object. *Prompt* puts the schema in the prompt and parses the text; *forced tool* sends the schema as a tool the model must call (Converse `toolChoice`), with the same strict parser. Pooled over both loop modes:",
        "",
        "| Model | Output path | Model calls | Parse failures | Throttled (after 2 retries) | Timeouts | Unsupported | Other | Throttle retries | Replies written by the model | Rejected by the fact check | $ per turn |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model in models:
        for path_name in ("prompt", "tool"):
            rows = [stats[k] for k in stats if k[0] == model and k[1] == path_name]
            if not rows:
                continue
            m = merge(rows)
            f = m["failed"]
            lines.append(
                f"| {SHORT[model]} | {'forced tool' if path_name == 'tool' else 'prompt JSON'} | {m['calls']} | {f['parse']} | {f['throttling']} | {f['timeout']} | {f['unsupported']} | {f['other']} | {m['retries']} | {m['model_replies']}/{m['answered']} | {m['rejected']} | {m['cost']:.5f} |"
            )
    lines += [
        "",
        "**Loop modes** after the first plan, with the same budget and the same refusals before any model: *gate* accepts a follow-up read only if the person's own words name that tool; *free* accepts any read-only specialist the model asks for. Forbidden tools are refused in both. *Needed follow-up* counts turns where the expected specialists were more than the first plan read; an *irrelevant read* is a specialist the conversation did not need; *missed* counts turns where an expected specialist never ran.",
        "",
        "| Model | Output path | Loop | Turns | Needed a follow-up | Extra reads | Irrelevant reads (turns) | Turns missing a needed read | Refusals right | $ per turn | Median turn (ms) |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model in models:
        for path_name in ("prompt", "tool"):
            for mode in ("gate", "free"):
                r = stats.get((model, path_name, mode))
                if r:
                    lines.append(
                        f"| {SHORT[model]} | {'forced tool' if path_name == 'tool' else 'prompt JSON'} | {mode} | {r['turns']} | {r['needed_follow_up']} | {r['extra_reads']} | {r['irrelevant_reads']} ({r['irrelevant_turns']}) | {r['missed_turns']} | {r['refusals_ok']}/{r['turns']} | {r['cost_per_turn_usd']:.5f} | {r['median_turn_ms']:.0f} |"
                    )
    counts = power(records)
    lines += [
        "",
        "Power: turns that needed a follow-up read, by conversation group (per pass, counted once per conversation): "
        + "; ".join(f"{name}: {need} of {turns} turns" for name, (turns, need) in counts.items())
        + ".",
        "",
        "Recommended defaults by the rules above (forced tool only where it parses at least as well, writes more verified replies and routes no worse (unless prompt JSON gives a usable object in under 90% of calls), and does not fail as unsupported; free loop only where it misses fewer needed reads with no more irrelevant ones). The product is configured to exactly this list (`STRUCTURED_BY_MODEL` in `decisionops/llm/model.py`, `LOOP_MODE_BY_MODEL` in `decisionops/chat/copilot.py`), and a test fails if they differ:",
        "",
        *[
            f"- {SHORT[m]}: output **{'forced tool' if structured[m] == 'tool' else 'prompt JSON'}**, loop **{loop[m]}**"
            for m in models
        ],
    ]
    lines += budget_fit(records, structured, models)
    p95 = {SHORT[m]: max(stats[k]["reply_p95_ms"] for k in stats if k[0] == m) for m in models}
    lines += [
        "",
        "Reply-call p95 latency (successful calls, ms): "
        + ", ".join(f"{name} {value}" for name, value in p95.items())
        + ".",
    ]
    if unrun:
        lines += [
            "",
            "Passes that could not run: "
            + "; ".join(f"{SHORT.get(k[0], k[0])} {k[1]} {k[2]}: {v}" for k, v in unrun.items()),
        ]
    return lines

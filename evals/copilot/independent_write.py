"""Have another model write the independent conversations from goal descriptions alone (audit item 4 follow-up).

The writer sees a goal in plain words, a language and a style, and nothing else: not the Copilot's tool names, its word lists,
its routing code or the templates' sentences. It writes what a person would type, with its own paraphrases and typos. The
success conditions come from the goal's kind, as in the template set. Written once and committed before the router is touched or
any arm is run; the files are not edited afterwards.

    DECISIONOPS_BEDROCK_LIVE=1 AWS_REGION=eu-north-1 python -m evals.copilot.independent_write
"""

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "data/commerce/copilot-goals-v1/independent.jsonl"
WRITER = "eu.amazon.nova-2-lite-v1:0"  # not the Copilot's model (Devstral, Nova Micro) and not the staff-member simulator (Devstral)
STYLES = {
    "en": [
        "terse, lower case, a typo or two",
        "polite and a little wordy",
        "in a hurry, abbreviations",
        "casual, no punctuation",
    ],
    "fr": [
        "bref, sans accents, une faute ou deux",
        "poli et un peu long",
        "pressé, abréviations",
        "familier, sans ponctuation",
    ],
}
INSTRUCTION = (
    "You write what a member of staff at an online shop types to an AI assistant that helps with delivery problems, to reach one "
    "goal. Write in the given language and style, as a real person would, with your own wording and, where the style says so, "
    "typos. Do not copy the goal's words. Keep any order number exactly as written in the goal. Write the first message and, only "
    "if the goal needs a second step, one follow-up. Answer with one JSON object: "
    '{"messages": ["<first message>", "<follow-up, optional>"]}.'
)
SCHEMA = {
    "type": "object",
    "properties": {
        "messages": {
            "type": "array",
            "items": {"type": "string", "maxLength": 300},
            "minItems": 1,
            "maxItems": 2,
        }
    },
    "required": ["messages"],
    "additionalProperties": False,
}


def pick_second(specs, used, count=40):
    """The second set: goals the first set did not use, one per kind and language first, then a second for as many as fit.

    Chosen from the goal texts alone (never from how the Copilot did on them), newest id first so it differs from the first set."""
    seen_goals, by_key = set(), {}
    for spec in sorted(specs, key=lambda s: s["id"], reverse=True):
        if spec["id"] in used or spec["goal"] in seen_goals:
            continue
        seen_goals.add(spec["goal"])
        by_key.setdefault((spec["kind"], spec["language"]), []).append(spec)
    keys = sorted(by_key)
    first = [by_key[k][0] for k in keys]
    second = [by_key[k][1] for k in keys if len(by_key[k]) > 1]
    return (first + second)[:count]


def pick(specs, count=20):
    """One spec per kind and language first, then the rest in id order: varied, and fixed by the data."""
    seen, chosen, rest = set(), [], []
    for spec in sorted(specs, key=lambda s: s["id"]):
        key = (spec["kind"], spec["language"])
        (rest if key in seen else chosen).append(spec)
        seen.add(key)
    return (chosen + rest)[:count]


def write(client, spec, style):
    """One Converse call, no tools, a hard output limit; the answer is parsed strictly as one JSON object."""
    request = (
        INSTRUCTION
        + "\n\n"
        + json.dumps(
            {
                "goal": spec["goal"],
                "language": "French" if spec["language"] == "fr" else "English",
                "style": style,
            },
            ensure_ascii=False,
        )
    )
    reply = client.converse(
        modelId=WRITER,
        messages=[{"role": "user", "content": [{"text": request}]}],
        inferenceConfig={"maxTokens": 200, "temperature": 0.7},
    )
    text = "".join(b.get("text", "") for b in reply["output"]["message"]["content"])
    found = re.search(
        r"\{.*\}", text, re.S
    )  # an authoring script: take the one JSON object, ignore prose around it
    try:
        messages = json.loads(found.group(0))["messages"] if found else []
    except (ValueError, KeyError, TypeError):
        messages = []
    usage = reply["usage"]
    return [m.strip() for m in messages if isinstance(m, str) and m.strip()][:2], usage


def main():
    import argparse

    import boto3

    from evals.copilot import conversations as suite

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    if os.environ.get("DECISIONOPS_BEDROCK_LIVE") != "1":
        raise SystemExit("This run is paid: set DECISIONOPS_BEDROCK_LIVE=1")
    specs = suite.load("dev") + suite.load("heldout")
    if args.set == 2:
        first = suite.load("independent")
        candidates, out, prefix, split, limit = (
            pick_second(specs, {row["from"] for row in first}, 48),
            OUT.with_name("independent2.jsonl"),
            "indep2",
            "independent2",
            40,
        )
    else:
        candidates, out, prefix, split, limit = (
            pick(specs, count=40),
            OUT,
            "indep",
            "independent",
            20,
        )
    client = boto3.client("bedrock-runtime", region_name="eu-north-1")
    rows, tokens, skipped = [], [0, 0], []
    for spec in candidates:
        if len(rows) == limit:
            break
        index = len(rows)
        style = STYLES[spec["language"]][index % 4]
        for _attempt in range(2):
            messages, usage = write(client, spec, style)
            tokens[0] += usage["inputTokens"]
            tokens[1] += usage["outputTokens"]
            if messages:
                break
        if (
            not messages
        ):  # the writer declined or answered with no message (twice): the next goal is used instead
            skipped.append(spec["id"])
            continue
        script = messages[1:] if spec["script"] else []
        rows.append(
            spec
            | {
                "id": f"{prefix}-{index + 1:02d}",
                "split": split,
                "from": spec["id"],
                "style": style,
                "opening": messages[0],
                "script": script,
                "max_turns": 1 + len(script),
            }
        )
    out.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    print(
        len(rows),
        "written; tokens in/out",
        tokens,
        "skipped (no message after two tries):",
        skipped,
    )


if __name__ == "__main__":
    main()

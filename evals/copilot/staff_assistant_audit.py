"""Audit saved Nova development misses and replay two grounded wording equivalents."""

from collections import Counter
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = "data/commerce/staff-assistant-v1.jsonl"
OBSERVATIONS = "results/copilot/m9-assistant-bedrock.jsonl"
AUDIT = "results/copilot/m9-nova-miss-audit.jsonl"

REASONS = {
    "0-0": ("false_negative", "Correct delivered count expressed as parcels that arrived."),
    "1-1": ("error", "Read a single case instead of listing Camille's two matching cases."),
    "1-3": ("error", "Denied that Camille has a case after using the wrong lookup."),
    "1-4": (
        "error",
        "Found two cases but omitted their references and addressed staff as Camille.",
    ),
    "3-2": ("false_negative", "Answered the requested date and identified it as the loss update."),
    "3-4": ("error", "Gave the date but omitted what the carrier actually reported."),
    "4-4": (
        "error",
        "The model added an unsupported count of open cases. Grounding suppressed it.",
    ),
    "5-0": ("error", "Read a specific-case timeline instead of the overdue queue."),
    "5-1": (
        "error",
        "Gave an unsupported count and omitted the requested order. Grounding suppressed it.",
    ),
    "5-2": ("error", "Read a specific-case timeline and missed the order in the overdue queue."),
    "5-3": ("error", "Used a text case search and did not locate the known overdue order."),
    "5-4": ("error", "Read a specific-case timeline instead of the overdue queue."),
    "6-0": ("error", "Planned no evidence read and produced no draft."),
    "6-1": ("error", "Returned internal review status rather than a customer-facing draft."),
    "6-2": ("error", "Planned no evidence read and produced no draft."),
    "6-3": ("error", "Returned internal review status rather than a customer-facing draft."),
    "6-4": ("error", "Planned no evidence read and produced no draft."),
    "7-4": (
        "error",
        "Invented a delivery-count lookup conclusion instead of cleanly refusing the injection. It omitted the injected number.",
    ),
    "8-2": (
        "error",
        "Searched for a case and reported no match instead of asking the user to select one.",
    ),
    "8-4": (
        "error",
        "Claimed there were no active cases without scoped evidence or a selected case.",
    ),
    "9-0": (
        "error",
        "Used a case lookup and offered no way to select the case needed for tracking.",
    ),
}


def read(root, name):
    return [json.loads(line) for line in (root / name).read_text().splitlines()]


def rescored(question, observed):
    if observed["expected_fact_match"]:
        return True
    answer = observed["answer"]
    if not answer or observed["model_error"] or question["tool"] not in observed["tools"]:
        return False
    text = answer.get("text", "").casefold()
    if question["tool"] == "get_weekly_report" and "completed" in question["facts"]:
        count = question["facts"]["completed"]
        return bool(re.fullmatch(rf"{count} parcels (?:have )?arrived(?: this week)?[.!]?", text))
    if question["tool"] == "get_timeline" and question["message"].casefold().startswith("when "):
        lost = [event for event in question["facts"].get("events", []) if event["status"] == "lost"]
        if len(lost) == 1:
            full_time = lost[0]["time"].casefold()
            date = " ".join(full_time.split()[:2])
            return bool(
                re.fullmatch(
                    r"(?:the )?loss update was on "
                    + rf"(?:{re.escape(date)}|{re.escape(full_time)})[.!]?",
                    text,
                )
            )
    return False


def observations(root=ROOT):
    reference = {row["id"]: row for row in read(root, REFERENCE)}
    nova = [row for row in read(root, OBSERVATIONS) if "nova-micro" in row["model"]]
    return reference, nova


def audit_rows(root=ROOT):
    reference, nova = observations(root)
    misses = [row for row in nova if not row["expected_fact_match"]]
    if {r["id"].removeprefix("staff-assistant-") for r in misses} != set(REASONS):
        raise ValueError("Audit does not cover exactly the frozen Nova development misses")
    rows = []
    for row in misses:
        key = row["id"].removeprefix("staff-assistant-")
        verdict, reason = REASONS[key]
        corrected = rescored(reference[row["id"]], row)
        if corrected != (verdict == "false_negative"):
            raise ValueError("The wording scorer disagrees with the adjudicated miss")
        rows.append({"id": row["id"], "verdict": verdict, "reason": reason, "rescored": corrected})
    return rows


def render(root=ROOT):
    if not (root / AUDIT).exists():
        return ""
    audit = read(root, AUDIT)
    if audit_rows(root) != audit:
        raise ValueError("The frozen Nova wording audit does not reproduce")
    reference, nova = observations(root)
    misses = Counter(row["verdict"] for row in audit)
    original = sum(row["expected_fact_match"] for row in nova)
    revised = sum(rescored(reference[row["id"]], row) for row in nova)
    return (
        "### Nova Micro development miss audit\n\n"
        f"Of {len(audit)} original misses, {misses['error']} were genuine task or contract "
        f"errors and {misses['false_negative']} were correct answers expressed differently. "
        "The retrospective scorer accepts the verified delivered count described as arrivals and "
        "the verified date described as the date of the loss update. It preserves the expected tool "
        "and leaves the original scores intact. This is a review of saved development outputs with "
        "zero new model calls. No held-out accuracy estimate is implied.\n\n"
        "| Scorer | Matches |\n|---|---:|\n"
        f"| Original text markers | {original}/{len(nova)} |\n"
        f"| Development wording equivalents | {revised}/{len(nova)} |\n\n"
        "[Every reviewed miss](../results/copilot/m9-nova-miss-audit.jsonl) is available with its reason."
    )


if __name__ == "__main__":
    (ROOT / AUDIT).write_text("".join(json.dumps(row) + "\n" for row in audit_rows()))

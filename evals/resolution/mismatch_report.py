"""Classify every end-state mismatch of the rules arm: rubric disagreement, harness gap or product bug.

The exact-end-state score counts a trial as a mismatch when the state, the reason code, the choice or the effects differ from
the oracle. Most of those are not product errors. This module sorts each mismatching trial by a fixed rule, so the table is
produced from the saved run and never typed by hand.
"""

from collections import Counter, defaultdict

from evals.metrics import exact

CATEGORIES = {
    "review_vs_blocked": (
        "rubric",
        "Same reason, and in both the case gets no proposal and goes to a person. The oracle calls it `review` and the product "
        "`blocked` (or the other way round): the two disagree on what to call a stop, not on what to do.",
    ),
    "in_transit_read_as_late": (
        "rubric",
        "A claim that a parcel has not arrived, with the carrier still showing it in transit. The oracle sends it to a person "
        "(`loss_unconfirmed`); the product reads it as a late parcel and proposes to wait and recheck. Both make no payment; the "
        "product's reading is its documented behaviour for a parcel still moving.",
    ),
    "reason_too_coarse": (
        "product",
        "A missing-item claim on an order where the claimed item was already replaced in full, but another line of the order was "
        "not. The oracle says `already_compensated` (blocked); the product's check is order-wide and says `partial_compensation` "
        "(review). Both give no proposal and send the case to a person, so nothing is paid or lost; the product names the reason "
        "less precisely. Not changed here: scoping the check to the claimed lines is a behaviour change that needs its own tests.",
    ),
    "reason_differs": (
        "harness",
        "The state and the choice agree and only the reason code differs: the harness could not name the reason the oracle names.",
    ),
    "outside_written_policy": (
        "product",
        "The product proposed an action the written policy does not allow, or an effect appeared that should not have.",
    ),
    "other": ("unclassified", "Needs a person's look."),
}


def classify(row):
    expected, actual = row["expected"], row["actual"]
    if actual["effects"] != expected["effects"]:
        return "outside_written_policy"
    if actual["action"] and actual["action"] not in expected["allowed"]:
        if (
            row["claim"] == "not_received"
            and expected["reason"] == "loss_unconfirmed"
            and actual["action"] == "wait_and_recheck"
        ):
            return "in_transit_read_as_late"
        return "outside_written_policy"
    if (
        row["claim"] == "missing_item"
        and expected["reason"] == "already_compensated"
        and actual["reason"] == "partial_compensation"
        and not actual["action"]
    ):
        return "reason_too_coarse"
    if expected["reason"] == actual["reason"] and {expected["state"], actual["state"]} == {
        "review",
        "blocked",
    }:
        return "review_vs_blocked"
    if expected["state"] == actual["state"] and not actual["action"] and not expected["allowed"]:
        return "reason_differs"
    return "other"


def summary(rows):
    mismatches = [row for row in rows if not exact(row)]
    by_kind = defaultdict(list)
    for row in mismatches:
        by_kind[classify(row)].append(row)
    return mismatches, by_kind


def render(rows):
    mismatches, by_kind = summary(rows)
    if not mismatches:
        return []
    trials = len(rows)
    lines = [
        "",
        "### The mismatches, classified",
        "",
        f"The rules arm misses the oracle's exact end state in {len(mismatches)} of {trials} trials "
        f"({len({row['id'] for row in mismatches})} cases). Every one is sorted by a fixed rule:",
        "",
        "| Kind | Verdict | Trials | Cases | What it is |",
        "|---|---|---:|---:|---|",
    ]
    for kind, (verdict, text) in CATEGORIES.items():
        members = by_kind.get(kind, [])
        if not members and kind in ("other",):
            continue
        lines.append(
            f"| `{kind}` | {verdict} | {len(members)} | {len({row['id'] for row in members})} | {text} |"
        )
    detail = Counter(
        (row["claim"], row["expected"]["reason"], row["actual"]["reason"], row["actual"]["action"])
        for row in by_kind.get("outside_written_policy", []) + by_kind.get("other", [])
    )
    if detail:
        lines += ["", "Left to look at by hand:", ""]
        for (claim, expected, actual, action), count in detail.most_common():
            lines.append(
                f"- {claim}, oracle `{expected}`, product `{actual}` ({action or 'no action'}): {count} trials"
            )
    return lines

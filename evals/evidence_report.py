"""Render frozen carrier evidence scores."""

from collections import defaultdict


def summarize(rows, *, show_estimated_cost=False):
    fields = defaultdict(lambda: [0, 0])
    totals = defaultdict(lambda: {"rows": 0, "calls_settled": 0, "cost_nanos": 0})
    for row in rows:
        key = row["model"]
        totals[key]["rows"] += 1
        for call in row["calls"]:
            if call["cost_nanos"] is not None:
                totals[key]["calls_settled"] += 1
                totals[key]["cost_nanos"] += sum(call["cost_nanos"].values())
        observed = {finding["field"]: finding["value"] for finding in row["findings"]}
        for field, expected in row["labels"].items():
            correct = field in observed and observed[field] == expected
            fields[(key, field)][0] += int(correct)
            fields[(key, field)][1] += 1
    print("| Model | Field | Correct | Labelled |")
    print("|---|---|---:|---:|")
    for (model, field), (correct, total) in sorted(fields.items()):
        print(f"| `{model}` | {field} | {correct} | {total} |")
    print()
    print("| Model | Examples | Usable responses | Settled calls |")
    print("|---|---:|---:|---:|")
    for model, total in sorted(totals.items()):
        usable = sum(row["model"] == model and row["outcome"] == "ok" for row in rows)
        print(f"| `{model}` | {total['rows']} | {usable} | {total['calls_settled']} |")
    if show_estimated_cost:
        print()
        print("| Model | Illustrative catalog estimate (USD) |")
        print("|---|---:|")
        for model, total in sorted(totals.items()):
            print(f"| `{model}` | ${total['cost_nanos'] / 1e9:.6f} |")


def compare(before, after):
    """Render a paired comparison, retaining rejected rows in every denominator."""

    def keyed(rows):
        result = {(row["id"], row["model"]): row for row in rows}
        if len(result) != len(rows):
            raise ValueError("Duplicate evidence comparison row")
        return result

    first, second = keyed(before), keyed(after)
    if first.keys() != second.keys() or not first:
        raise ValueError("Evidence runs must cover the same held-out pairs")
    fields = defaultdict(lambda: [0, 0, 0])
    coverage = defaultdict(lambda: [0, 0, 0])
    for key, old in first.items():
        new = second[key]
        if old["labels"] != new["labels"] or old["kind"] != new["kind"]:
            raise ValueError("Evidence labels or case kind changed")
        if not new.get("vision_only") or not new.get("protocol"):
            raise ValueError("The fixed record must identify its vision-only protocol")
        coverage_key = (old["model"], old["kind"])
        coverage[coverage_key][2] += 1
        for arm, row in enumerate((old, new)):
            valid = row["outcome"] == "ok"
            coverage[coverage_key][arm] += valid
            observed = {item["field"]: item["value"] for item in row["findings"]} if valid else {}
            for field, value in old["labels"].items():
                counts = fields[(old["model"], field)]
                counts[arm] += field in observed and observed[field] == value
        for field in old["labels"]:
            fields[(old["model"], field)][2] += 1
    lines = [
        "| Model | Field | Before | After |",
        "|---|---|---:|---:|",
    ]
    lines.extend(
        f"| `{model}` | {field} | {old}/{n} | {new}/{n} |"
        for (model, field), (old, new, n) in sorted(fields.items())
    )
    lines.extend(
        [
            "",
            "| Model | Input | Before passed validation | After passed validation |",
            "|---|---|---:|---:|",
        ]
    )
    lines.extend(
        f"| `{model}` | {kind} | {old}/{n} | {new}/{n} |"
        for (model, kind), (old, new, n) in sorted(coverage.items())
    )
    return "\n".join(lines)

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

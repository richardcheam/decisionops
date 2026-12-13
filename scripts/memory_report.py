"""Summarise a memory run (`scripts/memory_load.py`): peak per container, per phase and in total.

Reads samples.csv, phases.csv and run.json from the run directory and writes summary.json and
summary.md next to them. Every number comes from the sampled `docker stats` rows (the working set:
usage minus reclaimable page cache) or the kernel's own `memory.peak` (an upper bound: it counts
page cache). Nothing here is typed by hand.
"""

import csv
import json
import statistics
import sys
from pathlib import Path

MIB = 1024**2


def load(path):
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def main(directory):
    directory = Path(directory)
    samples = load(directory / "samples.csv")
    phases = [(float(r["epoch"]), r["phase"]) for r in load(directory / "phases.csv")]
    run = json.loads((directory / "run.json").read_text())

    def phase_of(stamp):
        name = "before"
        for start, label in phases:
            if stamp >= start:
                name = label
        return name

    project = run["project"]
    by_stamp = {}
    limits = {}
    for row in samples:
        stamp = float(row["epoch"])
        by_stamp.setdefault(stamp, {})[row["container"]] = int(row["mem_bytes"])
        if row["container"].startswith(project + "-"):
            limits[row["container"]] = int(row["limit_bytes"])
    short = lambda name: name.removeprefix(project + "-").rsplit("-", 1)[0]  # noqa: E731

    peaks, phase_total, phase_vm, overhead = {}, {}, {}, []
    peak_total = (0, None)
    for stamp, row in sorted(by_stamp.items()):
        containers = {k: v for k, v in row.items() if k.startswith(project + "-")}
        others = sum(v for k, v in row.items() if not k.startswith(("_", project + "-")))
        total = sum(containers.values())
        label = phase_of(stamp)
        for name, value in containers.items():
            peaks.setdefault(short(name), {}).setdefault(label, 0)
            peaks[short(name)][label] = max(peaks[short(name)][label], value)
        phase_total[label] = max(phase_total.get(label, 0), total)
        vm = row.get("_vm_total_used")
        if vm:
            phase_vm[label] = max(phase_vm.get(label, 0), vm)
            overhead.append(vm - total - others)
        if total > peak_total[0]:
            peak_total = (total, label)
    cgroup = {short(k): v for k, v in run["cgroup_peaks"].items()}
    table = []
    for name in sorted(peaks):
        overall = max(peaks[name].values())
        table.append({
            "service": name,
            "peak_mib": round(overall / MIB),
            "peak_phase": max(peaks[name], key=peaks[name].get),
            "cgroup_peak_mib": round(cgroup.get(name, 0) / MIB) if name in cgroup else None,
            "limit_mib": round(limits[next(n for n in limits if short(n) == name)] / MIB),
        })  # fmt: skip
    summary = {
        "containers": table,
        "sum_of_container_peaks_mib": round(sum(r["peak_mib"] for r in table)),
        "peak_total_mib": round(peak_total[0] / MIB),
        "peak_total_phase": peak_total[1],
        "peak_total_by_phase_mib": {k: round(v / MIB) for k, v in phase_total.items()},
        "vm_used_peak_mib": round(max(phase_vm.values()) / MIB) if phase_vm else None,
        "vm_other_than_containers_mib": {
            "median": round(statistics.median(overhead) / MIB),
            "max": round(max(overhead) / MIB),
        }
        if overhead
        else None,  # fmt: skip
        "exec": run["exec"],
        "stories": {
            "visitor_ok": sum(v["ok"] for v in run["visitor_stories"].values()),
            "visitor_total": len(run["visitor_stories"]),
            "visitor_replacements_created": sum(
                bool(v.get("replacement_created")) for v in run["visitor_stories"].values()
            ),
            "burst_visitor_ok": sum(v["ok"] for v in run["burst_visitor_stories"].values()),
            "burst_visitor_total": len(run["burst_visitor_stories"]),
            "mcp_intake_ok": sum(v["ok"] for v in run["mcp_intake"].values()),
            "burst_mcp_intake_ok": sum(v["ok"] for v in run["burst_mcp_intake"].values()),
            "errors": [
                v["error"]
                for d in (
                    run["visitor_stories"],
                    run["burst_visitor_stories"],
                    run["mcp_intake"],
                    run["burst_mcp_intake"],
                )
                for v in d.values()
                if not v["ok"]
            ],
        },  # fmt: skip
        "reranker_enabled": run["reranker_enabled"],
        "per_phase_peak_mib": {
            n: {p: round(v / MIB) for p, v in sorted(d.items())} for n, d in sorted(peaks.items())
        },
        "oom_kills": {
            short(k): v.get("oom_kill", 0) for k, v in run.get("memory_events", {}).items()
        },
        "limit_hits": {short(k): v.get("max", 0) for k, v in run.get("memory_events", {}).items()},
    }
    (directory / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    lines = [
        "| Container | Peak working set (MiB) | In phase | Kernel peak incl. cache (MiB) | Limit (MiB) |",
        "|---|---:|---|---:|---:|",
    ]
    for r in table:
        lines.append(
            f"| {r['service']} | {r['peak_mib']} | {r['peak_phase']} | {r['cgroup_peak_mib']} | {r['limit_mib']} |"
        )
    lines.append(f"| **sum of the peaks** | **{summary['sum_of_container_peaks_mib']}** | | | |")
    lines.append(
        f"| **highest total at one instant** | **{summary['peak_total_mib']}** | {summary['peak_total_phase']} | | |"
    )
    (directory / "summary.md").write_text("\n".join(lines) + "\n")
    print((directory / "summary.md").read_text())
    print(json.dumps({k: v for k, v in summary.items() if k != "containers"}, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])

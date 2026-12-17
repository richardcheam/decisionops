"""Generate the M11-scale tables and plots from complete, frozen JSONL records."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import mean

from evals.metrics import bootstrap, quantile
from evals.scale.m11_scale_protocol import ARMS, EF_VALUES, FILTERS

NAMES = {
    "exact": "PostgreSQL exact",
    "vector": "pgvector float32",
    "halfvec": "pgvector float16",
    "qdrant": "Qdrant float32",
}
FILTER_NAMES = {"all": "No filter", "region": "10% region", "store": "1% store"}


def read_results(path: Path) -> tuple[dict, list[dict]]:
    with path.open() as stream:
        manifest = json.loads(stream.readline())
        records = [json.loads(line) for line in stream]
    by_key = {record["key"]: record for record in records}
    if len(by_key) != len(records) or "complete" not in by_key or "build" not in by_key:
        raise ValueError(f"{path} has incomplete or duplicate records")
    arm, size = manifest["arm"], manifest["rows"]
    attempts = [row for row in records if row["key"].startswith("attempt:")]
    build = by_key["build"]
    summary = []
    for filter_name in FILTERS:
        for ef in (0,) if arm == "exact" else EF_VALUES:
            prefix = f"{filter_name}:{ef}"
            rows = [by_key[f"{prefix}:{query}"] for query in manifest["query_ids"]]
            recall = [row["recall_at_10"] for row in rows]
            times_ms = [row["latency_ns"] / 1e6 for row in rows]
            finish = by_key[f"finish:{prefix}"]
            summary.append(
                {
                    "arm": arm,
                    "size": size,
                    "filter": filter_name,
                    "ef": ef,
                    "recall": mean(recall),
                    "query_count": len(rows),
                    "recall_ci": bootstrap(recall, seed=11032),
                    "p50": quantile(times_ms, 0.5),
                    "p95": quantile(times_ms, 0.95),
                    "qps": 1000 / mean(times_ms),
                    "mean_returned": mean([len(row["ids"]) for row in rows]),
                    "index_seconds": build["index_seconds"],
                    "load_seconds": build["load_seconds"],
                    "disk_bytes": build["disk_bytes"],
                    "index_bytes": build["index_bytes"],
                    "build_peak_memory": build["resources"]["lifetime_peak_memory_bytes"],
                    "query_memory": finish["resources"]["memory_bytes"],
                    "query_anon": finish["resources"]["anon_bytes"],
                    "attempts": len(attempts),
                    "host": attempts[0]["host"],
                    "version": manifest["engine_version"],
                }
            )
    return manifest, summary


def collect(directory: Path, sizes: list[int], *, smoke: bool) -> list[dict]:
    summaries = []
    reference = None
    for size in sizes:
        if not smoke and size not in (100_000, 1_000_000):
            raise ValueError(f"{size} is not a measured benchmark size")
        for arm in ARMS:
            manifest, rows = read_results(directory / f"{size}-{arm}.jsonl")
            if (manifest["rows"], manifest["arm"], manifest["smoke"]) != (size, arm, smoke):
                raise ValueError("Result manifest does not match report parameters")
            identity = {
                key: manifest[key] for key in ("dataset_sha256", "runner_sha256", "query_ids")
            }
            if reference is not None and reference != identity:
                raise ValueError("Run cohorts or executable differ")
            reference = identity
            summaries.extend(rows)
    return summaries


def plot(rows: list[dict], sizes: list[int], path: Path, *, smoke: bool) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, LogLocator

    matplotlib.rcParams["svg.hashsalt"] = "decisionops-m11-scale"
    fig, grid = plt.subplots(
        len(sizes), 3, squeeze=False, layout="constrained", figsize=(10.8, 3.2 * len(sizes) + 0.4)
    )
    markers = {"exact": "x", "vector": "o", "halfvec": "^", "qdrant": "s"}
    recall_floor = max(0, min(90, min(100 * row["recall"] for row in rows) - 2))
    for size, axes in zip(sizes, grid, strict=True):
        for (filter_name, title), axis in zip(FILTER_NAMES.items(), axes, strict=True):
            for arm, name in NAMES.items():
                points = [
                    row
                    for row in rows
                    if (row["arm"], row["size"], row["filter"]) == (arm, size, filter_name)
                ]
                axis.plot(
                    [row["p95"] for row in points],
                    [100 * row["recall"] for row in points],
                    marker=markers[arm],
                    label=name,
                    linewidth=1.25,
                )
            axis.set_title(f"{size:,} vectors · {title}", fontsize=10)
            axis.set_xscale("log")
            axis.xaxis.set_major_locator(LogLocator(base=10, subs=(1, 2, 5)))
            axis.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}"))
            axis.xaxis.set_minor_formatter(FuncFormatter(lambda *_: ""))
            axis.set_ylim(recall_floor, 101)
            axis.grid(alpha=0.22)
            axis.set_xlabel("p95 latency (ms, log scale)")
        axes[0].set_ylabel("Recall@10 (%)")
    handles, labels = grid[0][0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="outside upper center",
        ncols=4,
        frameon=False,
        title="Smoke fixture timings" if smoke else None,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, metadata={"Date": None} if path.suffix == ".svg" else {})
    if path.suffix == ".svg":
        path.write_text("\n".join(line.rstrip() for line in path.read_text().splitlines()) + "\n")
    plt.close(fig)


def markdown(rows: list[dict], sizes: list[int], *, smoke: bool) -> str:
    lines = ["## Vector search at scale", ""]
    if smoke:
        lines.extend(["These results are from a smoke test with a small subset of SIFT1M.", ""])
    host = rows[0]["host"]
    size_list = " and ".join(f"{size:,}" for size in sizes)
    lines.extend(
        [
            f"The benchmark used {size_list} 128-dimensional SIFT descriptors and Euclidean distance. "
            f"Each setting ran the same {rows[0]['query_count']} queries per filter and corpus size.",
            f"It ran on one {host['cpu_model']} host with {host['meminfo']['MemTotal'].strip()} total RAM, "
            f"using at most {host['container_cpu_limit']:g} CPUs and "
            f"{host['container_memory_limit_bytes'] / 1024**3:g} GiB per engine.",
            "The 10% and 1% filters were balanced equality predicates on synthetic region and store fields.",
            "The unindexed PostgreSQL scan supplied exact neighbors for each filter and corpus size. "
            "At full size, unfiltered exact results were checked against the public SIFT1M ground truth.",
            "Recall credits results tied at the exact tenth-neighbor distance. Intervals are query-bootstrap 95% intervals.",
            "QPS is the reciprocal of mean client latency with one request in flight.",
            "",
            "| Vectors | Engine | Filter | ef | Recall@10 (95% CI) | p50 ms | p95 ms | QPS | Mean hits |",
            "|---:|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for row in rows:
        low, high = row["recall_ci"]
        lines.append(
            f"| {row['size']:,} | {NAMES[row['arm']]} | {FILTER_NAMES[row['filter']]} | {row['ef'] or '—'} "
            f"| {row['recall']:.1%} ({low:.1%}–{high:.1%}) | {row['p50']:.2f} | {row['p95']:.2f} "
            f"| {row['qps']:.1f} | {row['mean_returned']:.2f} |"
        )
    lines.extend(
        [
            "",
            "| Vectors | Engine | Load s | Index build s | Disk MiB | HNSW MiB | Build peak RAM MiB | Query RAM MiB | Query anonymous RAM MiB |",
            "|---:|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    mib = 1024**2
    for row in rows:
        if row["filter"] != "all" or row["ef"] not in (0, EF_VALUES[0]):
            continue
        related = [
            point for point in rows if (point["size"], point["arm"]) == (row["size"], row["arm"])
        ]
        query_max = max(point["query_memory"] for point in related)
        query_anon = max(point["query_anon"] for point in related)
        index = f"{row['index_bytes'] / mib:.1f}" if row["index_bytes"] is not None else "—"
        lines.append(
            f"| {row['size']:,} | {NAMES[row['arm']]} | {row['load_seconds']:.1f} "
            f"| {row['index_seconds']:.1f} | {row['disk_bytes'] / mib:.1f} | {index} "
            f"| {row['build_peak_memory'] / mib:.1f} | {query_max / mib:.1f} | {query_anon / mib:.1f} |"
        )
    lines.extend(
        [
            "",
            "Memory is cgroup usage including charged file cache. Query memory is the largest post-cohort reading. "
            "The build peak includes startup and ingest, and covers the container lifetime up to build completion. "
            "PostgreSQL disk is total relation size. Qdrant disk is the collection directory's allocated size.",
            "",
            "[SIFT1M ground truth](https://github.com/erikbern/ann-benchmarks#data-sets)",
        ]
    )
    return "\n".join(lines) + "\n"


def decision_guide(rows: list[dict], sizes: list[int]) -> str:
    lines = [
        "## Choosing a vector engine",
        "",
        "DecisionOps keeps pgvector so policy evidence can be versioned and filtered in the case database. "
        "A separate search service adds an index to build, synchronize, back up, and monitor.",
        "",
        "The benchmark compared the lowest observed p95 latency among approximate settings with at least 95% "
        "mean recall@10. Values describe a single-client, local benchmark with balanced metadata filters.",
        "",
        "| Vectors | Filter | Fastest qualifying pgvector setting | Fastest qualifying Qdrant setting |",
        "|---:|---|---|---|",
    ]
    crossovers: dict[str, list[int]] = {mode: [] for mode in FILTERS}
    for size in sizes:
        for mode, title in FILTER_NAMES.items():
            qualified = [
                row
                for row in rows
                if row["size"] == size and row["filter"] == mode and row["recall"] >= 0.95
            ]
            pg = min(
                (row for row in qualified if row["arm"] in ("vector", "halfvec")),
                key=lambda row: row["p95"],
                default=None,
            )
            qdrant = min(
                (row for row in qualified if row["arm"] == "qdrant"),
                key=lambda row: row["p95"],
                default=None,
            )
            if qdrant is not None and (pg is None or qdrant["p95"] < pg["p95"]):
                crossovers[mode].append(size)

            def label(row: dict | None) -> str:
                if row is None:
                    return "Below recall target"
                return f"{NAMES[row['arm']]} ef={row['ef']}, {row['p95']:.2f} ms"

            lines.append(f"| {size:,} | {title} | {label(pg)} | {label(qdrant)} |")
    lines.append("")
    for mode, title in FILTER_NAMES.items():
        first = next(iter(crossovers[mode]), None)
        if first is None:
            result = f"No Qdrant crossover was observed up to {max(sizes):,} vectors."
        elif first == min(sizes):
            result = f"Qdrant first led at {first:,} vectors, the smallest tested size."
        else:
            result = f"Qdrant first led at {first:,} vectors among the tested sizes."
        lines.append(f"- **{title}.** {result}")
    lines.extend(
        [
            "",
            "The synthetic filters, SIFT descriptor distribution, and forced PostgreSQL HNSW plans limit "
            "transfer to production. Recheck with the production filter distribution and include the PostgreSQL "
            "planner's exact filtered path before deciding to operate a second engine.",
        ]
    )
    return "\n".join(lines) + "\n"


def render(root=Path(__file__).resolve().parents[2]):
    frozen = root / "results/scale/m11-scale"
    if not frozen.exists():
        return ""
    sizes = [100_000, 1_000_000]
    rows = collect(frozen, sizes, smoke=False)
    return (
        markdown(rows, sizes, smoke=False).rstrip()
        + "\n\n![Recall and latency by engine and filter](assets/m11-scale-recall-latency.svg)\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path, required=True)
    parser.add_argument("--sizes", type=int, nargs="+", default=[100_000, 1_000_000])
    parser.add_argument("--table", type=Path, required=True)
    parser.add_argument("--plot", type=Path, required=True)
    parser.add_argument("--guide", type=Path)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    if args.smoke and args.guide:
        parser.error("Decision guide requires measured records")
    rows = collect(args.records, args.sizes, smoke=args.smoke)
    plot(rows, args.sizes, args.plot, smoke=args.smoke)
    args.table.write_text(markdown(rows, args.sizes, smoke=args.smoke))
    if args.guide:
        args.guide.write_text(decision_guide(rows, args.sizes))


if __name__ == "__main__":
    main()

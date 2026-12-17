# M11-scale benchmark protocol

The experiment measures when approximate vector search warrants a second service for DecisionOps. It uses
100,000 and 1,000,000 base vectors from SIFT1M, 256 test queries selected before measuring either
scale, and 16 disjoint warm-up queries per arm and setting. Both scales use the same test queries. SIFT
vectors are precomputed 128-dimensional visual descriptors with integer coordinates. The benchmark
measures retrieval systems on Euclidean distance. Its distribution and dimension differ from the
policy embeddings.

[Public ANN-Benchmarks datasets](https://github.com/erikbern/ann-benchmarks#data-sets)

| Arm | Storage and search |
|---|---|
| Exact | PostgreSQL sequential scan over float32 vectors, with no index |
| pgvector float32 | Native `vector` heap and HNSW index, strict-order iterative scans |
| pgvector float16 | Native `halfvec` heap and HNSW index, strict-order iterative scans |
| Qdrant float32 | On-disk vectors, on-disk HNSW, indexed store and region payloads |

HNSW settings are fixed before evaluation at `m=16`, construction `ef=64`, and search
`ef=40, 100, 200`. PostgreSQL plans are checked to confirm the expected sequential or HNSW
scan. Qdrant may use its payload-aware graph and retains its internal search planner.
Index builds use one worker at a time, and containers have the same limits of two CPUs
and 2 GiB of RAM. Every timed call retrieves up to ten identifiers over a warm local
connection with one request in flight. Its latency includes client request preparation and
response parsing. Reported serial QPS divides total queries by the sum of those request times.
Results outside the filter fail the benchmark. Missing approximate candidates reduce recall.

The synthetic region and store fields are base row IDs modulo 10 and 100. Query IDs select
their corresponding buckets. The exact scan produces a top-ten distance cutoff for every
query and filter. Exact unfiltered distances at 1M also cross-check the public ground truth.
To credit true ties consistently across engines, the scorer computes exact squared distances
for returned IDs from the original integer vectors. The 100k subset uses a fresh exact
scan because the source neighbors refer to the full million vectors.

The report compares the lowest p95 latencies that meet 95% mean recall@10. Crossover
estimates apply to the measured scales, settings, and balanced filter workload. The
protocol omits concurrent writes, concentrated tenants, and high-dimensional policy
embeddings. SIFT integer coordinates fit exactly in half precision, so this dataset measures
halfvec storage and search behavior without measuring the quantization loss of typical
float32 embeddings.

## Local reproduction

Docker access, Linux cgroup v2, `uv`, and `tmux` are required. The dedicated Compose project
binds engine ports to loopback. On the benchmark machine, the Docker socket is available
through `sg docker -c`. When the current shell already has access, run the script directly.

```bash
export UV_CACHE_DIR=/mnt/hdd/cache/uv UV_LINK_MODE=copy
uv sync --locked --all-groups
mkdir -p runs/m11scale
curl -fL --retry 2 -C - \
  'https://storage.googleapis.com/ann-datasets/ann-benchmarks/sift-128-euclidean.hdf5?generation=1692064809020613' \
  -o runs/m11scale/sift-128-euclidean.hdf5
sha256sum runs/m11scale/sift-128-euclidean.hdf5
```

The expected SHA-256 is `dd6f0a6ed6b7ebb8934680f861a33ed01ff33991eaee4fd60914d854a0ca5984`.
The original is 525,128,288 bytes. The local machine had 7.6 GiB total RAM and 36 GiB
of available disk before setup. Use the same laptop for each engine and schedule timing
when other training, model evaluation, and benchmark workloads are idle. The script starts
one engine at a time, checks for at least 28 GiB free before a measured series, and checks
for at least 20 GiB remaining during ingestion, Qdrant optimization, and query batches.

```bash
sg docker -c 'scripts/m11_scale.sh smoke'
tmux new -d -s m11scale 'sg docker -c "scripts/m11_scale.sh measured --resume" > runs/m11scale/run.log 2>&1; echo "EXIT=$?" >> runs/m11scale/run.log'
```

After startup, check `runs/m11scale/run.log`. Each arm and corpus size writes a separate
JSONL file with one line per completed query. Reuse the same command and `--resume` after
interruptions. Preserve the dedicated volumes while resuming. PostgreSQL commits each
load and index build with its corresponding completion marker. Qdrant resumes deterministic
upserts by batch and tracks the transition to indexing. A resumed Qdrant build records
elapsed wall time including interruptions, which should be identified when comparing build costs.
The run records host memory, swap, and load for each engine attempt. Container memory includes
the page cache charged to the engine cgroup. The query memory statistic is the highest
end-of-setting snapshot.

After a complete run, freeze the measured JSONL files and regenerate the report and plot.

```bash
mkdir -p results/m11-scale
cp runs/m11scale/measured/*.jsonl results/m11-scale/
uv run --locked --with matplotlib==3.10.8 python -m evals.m11_scale_report \
  --records results/m11-scale \
  --table runs/m11scale/evaluation.md \
  --guide runs/m11scale/architecture.md \
  --plot docs/assets/m11-scale-recall-latency.svg
```

Use the generated sections for `docs/evaluation.md` and `docs/architecture.md`.
Remove the benchmark containers and dedicated volumes after verifying the frozen files.

```bash
sg docker -c 'docker compose -f evals/m11_scale.compose.yaml down --volumes'
```

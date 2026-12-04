"""Resumable single-client SIFT1M benchmark. See docs/plan/M11_SCALE.md."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import numpy as np
import psycopg
from psycopg import sql

SIFT_SHA256 = "dd6f0a6ed6b7ebb8934680f861a33ed01ff33991eaee4fd60914d854a0ca5984"
SEED = 112032
QUERY_COUNT = 256
WARMUPS = 16
TOP_K = 10
BATCH = 2048
EF_VALUES = (40, 100, 200)
FILTERS = {"all": 1, "region": 10, "store": 100}
ARMS = ("exact", "vector", "halfvec", "qdrant")
GIB = 1024**3


class Journal:
    def __init__(self, path: Path, header: dict, *, resume: bool) -> None:
        self.path = path
        self.records: dict[str, dict] = {}
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x") as stream:
                stream.write(json.dumps(header, sort_keys=True) + "\n")
            return
        if not resume:
            raise ValueError(f"{path} exists, use --resume")
        with path.open("r+b") as stream:
            first = stream.readline()
            if first != (json.dumps(header, sort_keys=True) + "\n").encode():
                raise ValueError(f"{path} has a different workload")
            while line := stream.readline():
                if not line.endswith(b"\n"):
                    stream.truncate(stream.tell() - len(line))
                    break
                record = json.loads(line)
                if record["key"] in self.records:
                    raise ValueError(f"{path} contains duplicate key {record['key']}")
                self.records[record["key"]] = record

    def append(self, record: dict) -> None:
        if record["key"] in self.records:
            raise ValueError(f"duplicate key {record['key']}")
        with self.path.open("a") as stream:
            stream.write(json.dumps(record, sort_keys=True, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        self.records[record["key"]] = record


def recall_at_ten(ids: list[int], distances: list[int], cutoff: int) -> float:
    return (
        len({index for index, dist in zip(ids, distances, strict=True) if dist <= cutoff}) / TOP_K
    )


def exact_squared_distances(train, query: np.ndarray, ids: list[int]) -> list[int]:
    if not ids:
        return []
    ordered = sorted(set(ids))
    delta = np.asarray(train[ordered], dtype=np.int32) - query.astype(np.int32)
    distances = dict(zip(ordered, np.einsum("ij,ij->i", delta, delta).tolist(), strict=True))
    return [int(distances[index]) for index in ids]


def workload(query_count: int) -> tuple[list[int], list[int]]:
    ids = np.random.default_rng(SEED).permutation(10_000)[: query_count + WARMUPS].tolist()
    return ids[:WARMUPS], ids[WARMUPS:]


def ensure_disk(paths: list[Path], *, gib: int = 20) -> None:
    for path in paths:
        if shutil.disk_usage(path).free < gib * GIB:
            raise RuntimeError(f"Need at least {gib} GiB free on the filesystem for {path}")


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True).strip()


class Resources:
    """Linux cgroup v2 container usage, including the engine's charged file cache."""

    def __init__(self, container: str, disk_paths: list[Path]) -> None:
        self.container = container
        self.disk_paths = disk_paths
        self.inspected = json.loads(docker("inspect", container))[0]
        pid = self.inspected["State"]["Pid"]
        if not pid:
            raise ValueError(f"{container} is not running")
        cgroup = Path(f"/proc/{pid}/cgroup").read_text().split("0::", 1)[1].strip()
        self.cgroup = Path("/sys/fs/cgroup") / cgroup.lstrip("/")
        self.check()
        self.value("memory.current")

    def value(self, name: str) -> int:
        return int((self.cgroup / name).read_text())

    def snapshot(self) -> dict:
        stats = dict(
            line.split() for line in (self.cgroup / "memory.stat").read_text().splitlines()
        )
        return {
            "memory_bytes": self.value("memory.current"),
            "lifetime_peak_memory_bytes": self.value("memory.peak"),
            "anon_bytes": int(stats["anon"]),
            "file_bytes": int(stats["file"]),
        }

    def check(self) -> None:
        ensure_disk(self.disk_paths)

    def state(self) -> dict:
        config = self.inspected["HostConfig"]
        return {
            "container_image": self.inspected["Config"]["Image"],
            "container_image_id": self.inspected["Image"],
            "container_memory_limit_bytes": config["Memory"],
            "container_cpu_limit": config["NanoCpus"] / 10**9,
            "meminfo": {
                key: value
                for key, value in (
                    line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines()
                )
                if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}
            },
            "cpu_model": next(
                line.split(":", 1)[1].strip()
                for line in Path("/proc/cpuinfo").read_text().splitlines()
                if line.startswith("model name")
            ),
            "load_average": os.getloadavg(),
            "kernel": platform.release(),
            "free_disk_bytes": {
                str(path): shutil.disk_usage(path).free for path in self.disk_paths
            },
        }


def bucket_value(filter_name: str, query_id: int) -> int:
    return query_id % FILTERS[filter_name]


def validate_ids(ids: list[int], rows: int, filter_name: str, bucket: int) -> None:
    modulus = FILTERS[filter_name]
    if len(set(ids)) != len(ids) or any(
        not 0 <= index < rows or index % modulus != bucket for index in ids
    ):
        raise ValueError(f"Engine returned invalid ids for {filter_name}={bucket}: {ids}")


class Postgres:
    def __init__(self, arm: str, dimensions: int, size: int, resources: Resources) -> None:
        self.arm = arm
        self.dimensions = dimensions
        self.resources = resources
        self.conn = psycopg.connect(
            "postgresql://m11scale:m11scale@127.0.0.1:55436/m11scale", autocommit=True
        )
        self.kind = "halfvec" if arm == "halfvec" else "vector"
        self.table_name = f"vectors_{size}"
        self.table = sql.Identifier(self.table_name)
        self.index_name = f"{self.table_name}_hnsw"
        self.index = sql.Identifier(self.index_name)
        self.conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        self.conn.execute("SET max_parallel_workers_per_gather = 0")
        self.conn.execute("SET max_parallel_maintenance_workers = 0")
        self.conn.execute("SET maintenance_work_mem = '768MB'")
        self.conn.execute("SET jit = off")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS bench_build (key text PRIMARY KEY, seconds float8)"
        )
        self.version = self.conn.execute(
            "SELECT version() || ' / pgvector ' || extversion FROM pg_extension WHERE extname='vector'"
        ).fetchone()[0]

    def prepare(self, train, size: int, journal: Journal) -> None:
        # COPY and its completion marker share a transaction. An interrupted COPY rolls back.
        marker = self.table_name + "/copy"
        result = self.conn.execute(
            "SELECT seconds FROM bench_build WHERE key=%s", [marker]
        ).fetchone()
        if result is None:
            start = time.perf_counter()
            with self.conn.transaction(), self.conn.cursor() as cursor:
                cursor.execute(
                    sql.SQL(
                        "CREATE TABLE {} (id integer, store smallint, region smallint, "
                        "embedding {}({}))"
                    ).format(self.table, sql.Identifier(self.kind), sql.Literal(self.dimensions))
                )
                with cursor.copy(sql.SQL("COPY {} FROM STDIN").format(self.table)) as copy:
                    for offset in range(0, size, BATCH):
                        chunk = train[offset : min(offset + BATCH, size)]
                        data = "".join(
                            f"{idx}\t{idx % 100}\t{idx % 10}\t[{','.join(map(str, vector.tolist()))}]\n"
                            for idx, vector in enumerate(chunk.astype(np.int32), offset)
                        )
                        copy.write(data)
                        self.resources.check()
                load_seconds = time.perf_counter() - start
                cursor.execute("INSERT INTO bench_build VALUES (%s, %s)", [marker, load_seconds])
            self.conn.execute(sql.SQL("ANALYZE {}").format(self.table))
        else:
            load_seconds = result[0]

        dimensions, kind = self.conn.execute(
            "SELECT vector_dims(embedding::vector), pg_typeof(embedding)::text FROM "
            + self.table_name
            + " LIMIT 1"
        ).fetchone()
        if (dimensions, kind) != (self.dimensions, self.kind):
            raise ValueError("Selected PostgreSQL volume contains a different arm")

        index_seconds = 0.0
        index_bytes = 0
        if self.arm != "exact":
            marker = self.table_name + "/hnsw"
            result = self.conn.execute(
                "SELECT seconds FROM bench_build WHERE key=%s", [marker]
            ).fetchone()
            if result is None:
                start = time.perf_counter()
                with self.conn.transaction():
                    self.conn.execute(
                        sql.SQL(
                            "CREATE INDEX {} ON {} USING hnsw (embedding {}) "
                            "WITH (m=16, ef_construction=64)"
                        ).format(self.index, self.table, sql.Identifier(f"{self.kind}_l2_ops"))
                    )
                    index_seconds = time.perf_counter() - start
                    self.conn.execute(
                        "INSERT INTO bench_build VALUES (%s, %s)", [marker, index_seconds]
                    )
            else:
                index_seconds = result[0]
            index_bytes = self.conn.execute(
                "SELECT pg_relation_size(%s::regclass)", [self.index_name]
            ).fetchone()[0]
        table_bytes = self.conn.execute(
            "SELECT pg_total_relation_size(%s::regclass)", [self.table_name]
        ).fetchone()[0]
        if "build" not in journal.records:
            journal.append(
                {
                    "key": "build",
                    "load_seconds": load_seconds,
                    "index_seconds": index_seconds,
                    "disk_bytes": table_bytes,
                    "index_bytes": index_bytes,
                    "resources": self.resources.snapshot(),
                }
            )

    def statement(self, filter_name: str) -> sql.Composed:
        predicate = (
            sql.SQL(" WHERE {} = %s").format(sql.Identifier(filter_name))
            if filter_name != "all"
            else sql.SQL("")
        )
        return sql.SQL("SELECT id FROM {}{} ORDER BY embedding <-> %s::{} LIMIT 10").format(
            self.table, predicate, sql.Identifier(self.kind)
        )

    def parameters(self, query: np.ndarray, filter_name: str, bucket: int) -> list:
        value = "[" + ",".join(map(str, query.astype(np.int32).tolist())) + "]"
        return [value] if filter_name == "all" else [bucket, value]

    def configure(self, ef: int, query: np.ndarray, filter_name: str, bucket: int) -> dict:
        self.conn.execute(
            "SELECT set_config('enable_seqscan', %s, false)",
            ["on" if self.arm == "exact" else "off"],
        )
        if ef:
            self.conn.execute("SELECT set_config('hnsw.ef_search', %s, false)", [str(ef)])
            self.conn.execute("SET hnsw.iterative_scan = strict_order")
        plan = self.conn.execute(
            sql.SQL("EXPLAIN (FORMAT JSON) ") + self.statement(filter_name),
            self.parameters(query, filter_name, bucket),
        ).fetchone()[0][0]["Plan"]
        paths = []
        current = plan
        while current:
            paths.append(current["Node Type"])
            current = next(iter(current.get("Plans", [])), None)
        expected = "Seq Scan" if self.arm == "exact" else "Index Scan"
        if expected not in paths:
            raise ValueError(f"Expected {expected}, got {paths}")
        return {"plan": paths}

    def query(self, query: np.ndarray, filter_name: str, bucket: int, ef: int) -> list[int]:
        return [
            row[0]
            for row in self.conn.execute(
                self.statement(filter_name), self.parameters(query, filter_name, bucket)
            ).fetchall()
        ]


class Qdrant:
    def __init__(self, dimensions: int, size: int, resources: Resources) -> None:
        self.collection = f"vectors_{size}"
        self.path = f"/collections/{self.collection}"
        self.dimensions = dimensions
        self.resources = resources
        self.http = httpx.Client(base_url="http://127.0.0.1:56333", timeout=120, trust_env=False)
        self.version = self.request("GET", "/")["version"]

    def request(self, method: str, path: str, **kwargs):
        response = self.http.request(method, path, **kwargs)
        response.raise_for_status()
        body = response.json()
        return body.get("result", body)

    def disk_bytes(self) -> int:
        storage = f"/qdrant/storage/collections/{self.collection}"
        return int(docker("exec", self.resources.container, "du", "-s", "-B1", storage).split()[0])

    def prepare(self, train, size: int, journal: Journal) -> None:
        if "build" in journal.records:
            status = self.request("GET", self.path)
            self.require_ready(status, size)
            return
        response = self.http.get(self.path)
        if response.status_code == 404:
            self.request(
                "PUT",
                self.path,
                json={
                    "vectors": {"size": self.dimensions, "distance": "Euclid", "on_disk": True},
                    "on_disk_payload": True,
                    "hnsw_config": {
                        "m": 16,
                        "ef_construct": 64,
                        "on_disk": True,
                        "max_indexing_threads": 1,
                        "full_scan_threshold": 10,
                    },
                    "optimizers_config": {
                        "indexing_threshold": 0,
                        "max_optimization_threads": 1,
                        "default_segment_number": 2,
                    },
                },
            )
        else:
            response.raise_for_status()

        if "load-start" not in journal.records:
            journal.append({"key": "load-start", "unix_time": time.time()})
        for offset in range(0, size, BATCH):
            end = min(offset + BATCH, size)
            key = f"upload:{end}"
            if key in journal.records:
                continue
            ids = list(range(offset, end))
            self.request(
                "PUT",
                self.path + "/points?wait=true",
                json={
                    "batch": {
                        "ids": ids,
                        "vectors": train[offset:end].astype(np.int32).tolist(),
                        "payloads": [{"store": index % 100, "region": index % 10} for index in ids],
                    }
                },
            )
            journal.append({"key": key})
            self.resources.check()

        if "build-start" not in journal.records:
            count = self.request("POST", self.path + "/points/count", json={"exact": True})["count"]
            if count != size:
                raise ValueError("Qdrant storage and upload checkpoint disagree")
            journal.append(
                {"key": "build-start", "unix_time": time.time(), "disk_bytes": self.disk_bytes()}
            )
        started = journal.records["build-start"]
        for field in ("region", "store"):
            self.request(
                "PUT",
                self.path + "/index?wait=true",
                json={
                    "field_name": field,
                    "field_schema": "integer",
                },
            )
        self.request("PATCH", self.path, json={"optimizers_config": {"indexing_threshold": 1}})
        deadline = time.monotonic() + 7200
        while time.monotonic() < deadline:
            status = self.request("GET", self.path)
            if status["status"] == "green" and status["indexed_vectors_count"] == size:
                break
            if status["status"] == "red":
                raise RuntimeError(f"Qdrant optimizer failure: {status['optimizer_status']}")
            self.resources.check()
            time.sleep(2)
        else:
            raise TimeoutError("Qdrant did not finish indexing within two hours")
        self.require_ready(status, size)
        ended = time.time()
        disk_bytes = self.disk_bytes()
        journal.append(
            {
                "key": "build",
                "load_seconds": started["unix_time"] - journal.records["load-start"]["unix_time"],
                "index_seconds": ended - started["unix_time"],
                "disk_bytes": disk_bytes,
                "index_bytes": None,
                "disk_net_change_bytes": disk_bytes - started["disk_bytes"],
                "resources": self.resources.snapshot(),
                "segments": status["segments_count"],
            }
        )

    @staticmethod
    def require_ready(status: dict, size: int) -> None:
        if status["status"] != "green" or status["indexed_vectors_count"] != size:
            raise ValueError("Qdrant collection is not fully indexed")
        if any(field not in status["payload_schema"] for field in ("store", "region")):
            raise ValueError("Qdrant collection is missing a payload index")

    def configure(self, ef: int, query: np.ndarray, filter_name: str, bucket: int) -> dict:
        return {}

    def query(self, query: np.ndarray, filter_name: str, bucket: int, ef: int) -> list[int]:
        request = {
            "query": query.astype(np.int32).tolist(),
            "limit": TOP_K,
            "with_payload": False,
            "with_vector": False,
            "params": {"hnsw_ef": ef, "exact": False},
        }
        if filter_name != "all":
            request["filter"] = {"must": [{"key": filter_name, "match": {"value": bucket}}]}
        result = self.request("POST", self.path + "/points/query", json=request)
        return [p["id"] for p in result["points"]]


def run_queries(
    engine,
    dataset,
    size: int,
    warmups: list[int],
    queries: list[int],
    journal: Journal,
    exact: Journal | None,
    arm: str,
) -> None:
    train = dataset["train"]
    test = dataset["test"]
    warmup_vectors = {query_id: test[query_id] for query_id in warmups}
    query_vectors = {query_id: test[query_id] for query_id in queries}
    for filter_name in FILTERS:
        for ef in (0,) if arm == "exact" else EF_VALUES:
            prefix = f"{filter_name}:{ef}"
            if f"finish:{prefix}" in journal.records:
                continue
            first = warmups[0]
            paths = engine.configure(
                ef, warmup_vectors[first], filter_name, bucket_value(filter_name, first)
            )
            for query_id, vector in warmup_vectors.items():
                engine.query(vector, filter_name, bucket_value(filter_name, query_id), ef)
            for position, (query_id, vector) in enumerate(query_vectors.items()):
                key = f"{prefix}:{query_id}"
                if key in journal.records:
                    continue
                bucket = bucket_value(filter_name, query_id)
                start = time.perf_counter_ns()
                ids = engine.query(vector, filter_name, bucket, ef)
                latency_ns = time.perf_counter_ns() - start
                validate_ids(ids, size, filter_name, bucket)
                distances = exact_squared_distances(train, vector, ids)
                if exact is None:
                    if len(distances) != TOP_K:
                        raise ValueError(f"Exact scan returned only {len(distances)} ids")
                    cutoff = max(distances)
                else:
                    cutoff = exact.records[f"{filter_name}:0:{query_id}"]["cutoff"]
                if arm == "exact" and filter_name == "all" and size == len(train):
                    truth_ids = dataset["neighbors"][query_id, :TOP_K].tolist()
                    public_cutoff = max(exact_squared_distances(train, vector, truth_ids))
                    if cutoff != public_cutoff:
                        raise ValueError(
                            f"Exact search disagrees with public truth for query {query_id}"
                        )
                journal.append(
                    {
                        "key": key,
                        "query_id": query_id,
                        "filter": filter_name,
                        "bucket": bucket,
                        "ef": ef,
                        "latency_ns": latency_ns,
                        "ids": ids,
                        "squared_distances": distances,
                        "cutoff": cutoff,
                        "recall_at_10": recall_at_ten(ids, distances, cutoff),
                    }
                )
                if position % 32 == 0:
                    engine.resources.check()
            journal.append(
                {
                    "key": f"finish:{prefix}",
                    "settings": paths,
                    "resources": engine.resources.snapshot(),
                }
            )
            print(f"{size:,} {arm} {filter_name} ef={ef} complete", flush=True)


def run(args: argparse.Namespace) -> None:
    import h5py

    if args.size not in (100_000, 1_000_000) and not args.smoke:
        raise ValueError("Measured benchmark sizes are 100,000 and 1,000,000")
    if args.smoke and args.size > 10_000:
        raise ValueError("Smoke run is limited to 10,000 rows")
    if args.size < 1000:
        raise ValueError("Need at least ten qualifying vectors in every store")
    measured_queries = 8 if args.smoke else QUERY_COUNT
    warmups, queries = workload(measured_queries)
    with args.dataset.open("rb") as stream:
        dataset_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    if dataset_hash != SIFT_SHA256:
        raise ValueError(f"SIFT1M SHA-256 mismatch: {dataset_hash}")

    docker_root = Path(docker("info", "--format", "{{.DockerRootDir}}"))
    active_arms = docker("ps", "--filter", "name=^m11scale-", "--format", "{{.Names}}").splitlines()
    container = f"m11scale-{args.arm}"
    if active_arms != [container]:
        raise ValueError(f"Expected just {container}, got {active_arms}")
    if not args.smoke:
        ensure_disk([args.dataset.parent, args.output, docker_root], gib=24)
    resources = Resources(container, [args.dataset.parent, args.output, docker_root])
    with h5py.File(args.dataset, "r") as dataset:
        if dataset["train"].shape != (1_000_000, 128) or dataset["test"].shape != (10_000, 128):
            raise ValueError("Unexpected SIFT1M dataset shape")
        engine = (
            Qdrant(128, args.size, resources)
            if args.arm == "qdrant"
            else Postgres(args.arm, 128, args.size, resources)
        )
        manifest = {
            "key": "manifest",
            "dataset_sha256": dataset_hash,
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "rows": args.size,
            "dimensions": 128,
            "query_ids": queries,
            "warmup_query_ids": warmups,
            "smoke": args.smoke,
        }
        exact = None
        if args.arm != "exact":
            exact_path = args.output / f"{args.size}-exact.jsonl"
            if not exact_path.is_file():
                raise FileNotFoundError(f"Complete the exact scan first: {exact_path}")
            with exact_path.open() as stream:
                exact_manifest = json.loads(stream.readline())
            if any(exact_manifest.get(key) != value for key, value in manifest.items()):
                raise ValueError("Exact reference uses a different workload")
            exact = Journal(exact_path, exact_manifest, resume=True)
            if "complete" not in exact.records:
                raise ValueError("Exact reference is incomplete")
        journal = Journal(
            args.output / f"{args.size}-{args.arm}.jsonl",
            manifest
            | {
                "arm": args.arm,
                "engine_version": engine.version,
                "image_id": resources.inspected["Image"],
            },
            resume=args.resume,
        )
        if "complete" in journal.records:
            print("Run already complete")
            return
        attempt = sum(key.startswith("attempt:") for key in journal.records) + 1
        journal.append(
            {"key": f"attempt:{attempt}", "unix_time": time.time(), "host": resources.state()}
        )
        engine.prepare(dataset["train"], args.size, journal)
        run_queries(engine, dataset, args.size, warmups, queries, journal, exact, args.arm)
        journal.append({"key": "complete", "host": resources.state()})


def main() -> None:
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset", type=Path, default=Path("runs/m11scale/sift-128-euclidean.hdf5")
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.dataset.parent / ".m11scale.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args)


if __name__ == "__main__":
    main()

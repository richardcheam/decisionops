#!/usr/bin/env bash
# Run as a user with Docker access. See docs/plan/archive/M11_SCALE.md.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export UV_CACHE_DIR="${UV_CACHE_DIR:-/mnt/hdd/cache/uv}"
export UV_LINK_MODE="${UV_LINK_MODE:-copy}"
export PYTHONUNBUFFERED=1
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1
compose=(docker compose -f evals/scale/m11_scale.compose.yaml)
active_arm=""
trap 'if [[ -n "$active_arm" ]]; then "${compose[@]}" stop "$active_arm"; fi' EXIT

case "${1:-}" in
    smoke)
        output=runs/m11scale/smoke
        sizes=(4000)
        mode=(--smoke)
        ;;
    measured)
        output=runs/m11scale/measured
        sizes=(100000 1000000)
        mode=()
        ;;
    *)
        echo "Usage: $0 smoke|measured [--resume]" >&2
        exit 2
        ;;
esac
resume=()
if [[ "${2:-}" == "--resume" && "$#" == 2 ]]; then
    resume=(--resume)
elif [[ "$#" != 1 ]]; then
    echo "Usage: $0 smoke|measured [--resume]" >&2
    exit 2
fi

mkdir -p "$output"
exec 9>runs/m11scale/.m11scale-compose.lock
flock -n 9
docker_root=$(docker info --format '{{.DockerRootDir}}')
if [[ "${1}" == measured ]]; then
    for target in "$docker_root" "$output"; do
        free_bytes=$(df --output=avail -B1 "$target" | tail -1)
        if (( free_bytes < 28 * 1024 * 1024 * 1024 )); then
            echo "Need 28 GiB free before starting measured runs with four dedicated volumes" >&2
            exit 1
        fi
    done
fi
if [[ -n "$(docker ps --filter 'name=^m11scale-' --format '{{.Names}}')" ]]; then
    echo "Stop any running M11-scale engine before using the orchestrator" >&2
    exit 1
fi

for size in "${sizes[@]}"; do
    for arm in exact vector halfvec qdrant; do
        log="$output/$size-$arm.jsonl"
        if [[ -f "$log" && ${#resume[@]} == 1 ]]; then
            if tail -n 1 "$log" | jq -e '.key == "complete"' >/dev/null 2>&1; then
                continue
            fi
        fi
        active_arm="$arm"
        "${compose[@]}" up -d --wait "$arm"
        uv run --locked --with h5py==3.15.1 python -m evals.scale.m11_scale \
           --output "$output" --size "$size" --arm "$arm" "${mode[@]}" "${resume[@]}"
        "${compose[@]}" stop "$arm"
        active_arm=""
    done
done

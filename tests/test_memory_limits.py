"""The production Compose memory limits follow the saved measurement (results/m17h-memory).

A limit below the measured peak would get a service killed under the live site's own workload; a
service without a limit could starve the rest. Re-measure with deploy/production/memory-load.sh (see
docs/public-demo.md, "Memory") after a change that adds weight to a service, and update the limits.
"""

import json
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = ROOT / "results/m17h-memory/summary.json"
MIB = 1024 * 1024


def compose_services():
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("Requires the docker CLI to render the Compose file")
    out = subprocess.run(
        [
            docker,
            "compose",
            "-f",
            str(ROOT / "deploy/production/compose.prod.yaml"),
            "--profile",
            "*",
            "config",
            "--format",
            "json",
        ],  # fmt: skip
        capture_output=True,
        text=True,
        check=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "POSTGRES_PASSWORD": "ab",
            "DECISIONOPS_APP_IMAGE": "app:test",
            "DECISIONOPS_WEB_IMAGE": "web:test",
            "HOME": str(Path.home()),
        },
    )
    return json.loads(out.stdout)["services"]


def test_every_service_has_a_memory_limit_and_no_swap_of_its_own():
    for name, service in compose_services().items():
        assert service.get("mem_limit"), f"{name} has no memory limit"
        assert service["memswap_limit"] == service["mem_limit"], f"{name} may swap"


def test_limits_leave_headroom_over_the_measured_peaks():
    summary = json.loads(SUMMARY.read_text())
    services = compose_services()
    assert summary["reranker_enabled"] and summary["stories"]["errors"] == []
    assert not any(summary["oom_kills"].values())
    for row in summary["containers"]:
        limit = int(services[row["service"]]["mem_limit"]) / MIB
        assert limit >= row["peak_mib"] * 1.25, (
            f"{row['service']}: limit {limit:.0f} MiB is under 1.25 x the measured peak "
            f"{row['peak_mib']} MiB"
        )


def test_the_measured_peak_fits_the_recommended_host_with_spare_memory():
    """4 GiB host: the highest total at one instant plus about 0.8 GiB for the OS and Docker (an
    estimate, docs/public-demo.md) stays under 75% of memory, so the page cache and swap stay spare."""
    summary = json.loads(SUMMARY.read_text())
    assert summary["peak_total_mib"] + 820 <= 0.75 * 4096


def test_the_caps_together_stay_within_memory_and_swap_of_the_recommended_host():
    services = compose_services()
    running = [name for name in services if name not in {"migrate", "showcase-setup", "worker"}]
    total = sum(int(services[name]["mem_limit"]) for name in running) / MIB
    assert total <= 4096 + 2048 - 820, f"the limits add up to {total:.0f} MiB"

"""Run the same Commerce app and workers without Docker, using an isolated database.

Setup first: migrate, delivery_seed, npm ci && npm run build. No paid adapters unless
--mode bedrock, which also needs COMMERCE_LIVE_BEDROCK=1 and is held by the database
spend ledger. The caller owns the database and explicitly supplies its URL and demo password.
"""

import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8155)
    parser.add_argument(
        "--mode", choices=("mock-specialists", "llm", "bedrock"), default="mock-specialists"
    )
    parser.add_argument(
        "--agent-services",
        action="store_true",
        help="also run the webhook worker and the keyed agent MCP server (M17)",
    )
    parser.add_argument("--mcp-port", type=int, default=8766)
    args = parser.parse_args()
    if args.mode == "bedrock" and os.environ.get("COMMERCE_LIVE_BEDROCK") != "1":
        parser.error("Live Bedrock costs money: set COMMERCE_LIVE_BEDROCK=1 to allow it")
    if not os.environ.get("COMMERCE_DATABASE_URL"):
        parser.error("Set an isolated COMMERCE_DATABASE_URL")
    if len(os.environ.get("COMMERCE_STAFF_PASSWORD", "")) < 16:
        parser.error("Set an explicit fictional COMMERCE_STAFF_PASSWORD of at least 16 characters")
    env = dict(
        os.environ,
        COMMERCE_WEB_DIST=str(ROOT / "frontend/dist"),
        COMMERCE_STAFF_INVESTIGATION_MODE=args.mode,
        COMMERCE_ORIGINS=f"http://127.0.0.1:{args.port}",
        LANGSMITH_TRACING="false",
        LANGCHAIN_TRACING_V2="false",
    )
    children = []
    agent_commands = []
    if args.agent_services:
        for name in ("COMMERCE_INTEGRATION_SECRET", "COMMERCE_APPROVAL_LINK_SECRET"):
            if len(os.environ.get(name, "")) < 32:
                parser.error(f"Set {name} (32 or more characters) for the agent services")
        agent_commands = [
            [sys.executable, "-B", "-m", "decisionops.agents.webhook_worker"],
            [
                sys.executable,
                "-B",
                "-m",
                "uvicorn",
                "decisionops.mcp.agent:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(args.mcp_port),
            ],
        ]

    def stop(*_):
        for child in children:
            if child.poll() is None:
                child.terminate()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        for command in (
            *agent_commands,
            [sys.executable, "-B", "-m", "decisionops.agents.execution_worker", "run"],
            [
                sys.executable,
                "-B",
                "-m",
                "decisionops.agents.investigation_worker",
                "--step-delay",
                "0.1",
            ],
            [
                sys.executable,
                "-B",
                "-m",
                "uvicorn",
                "decisionops.api.app:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(args.port),
            ],
        ):
            children.append(subprocess.Popen(command, cwd=ROOT, env=env))
        while all(child.poll() is None for child in children):
            try:
                children[-1].wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
    finally:
        stop()
        for child in children:
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

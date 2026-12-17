"""Run durable background work and expiry cleanup for public demo sandboxes."""

import argparse
import logging
import os
from pathlib import Path
import signal
from threading import Event

from decisionops.agents import checkpoints, execution_worker, graph, investigation_worker
from decisionops.agents.observability import configured_tracer
from decisionops.agents.runs import transaction
from decisionops.llm.profiles import active as active_profile, validate as validate_profile
from decisionops.llm.public_bedrock import public_demo, public_models
from decisionops.store.sandbox import STORE_ID, SandboxRegistry, sandbox_control_engine
from decisionops.store.scheduled_sweep import run as scheduled_sweep

log = logging.getLogger(__name__)


def run_cycle(registry, initialized, stop):
    registry.cleanup()
    schemas = registry.active_schemas()
    initialized.intersection_update(schemas)
    models = public_models()
    mode = "llm" if models else "rules"
    model = active_profile().selection["default_small"] if models else None
    for schema in schemas:
        if stop.is_set():
            break
        try:
            with registry.worker_lease(schema) as engine:
                if engine is None:
                    continue
                if schema not in initialized:
                    graph.setup_checkpoints(engine)
                    checkpoints.setup_checkpoints(engine)
                    initialized.add(schema)
                with transaction(engine) as connection:
                    scheduled_sweep(connection, engine, STORE_ID, mode, model)
                execution_worker.work_once(engine)
                investigation_worker.work_once(engine, stop, tracer=configured_tracer())
        except Exception as error:
            # Keep other tenants serviceable and keep claims, inputs and credentials out of logs.
            log.error("Sandbox worker paused a visitor (%s)", type(error).__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--heartbeat-file", type=Path)
    args = parser.parse_args()
    if not public_demo() or os.environ.get("COMMERCE_STORE_ID", STORE_ID) != STORE_ID:
        parser.error("The sandbox worker requires public demo mode and the fictional demo-store")
    if public_models():
        validate_profile()
    stop = Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: stop.set())
    engine = sandbox_control_engine()
    registry = SandboxRegistry(engine)
    initialized = set()
    try:
        registry.initialize()
        while not stop.is_set():
            try:
                run_cycle(registry, initialized, stop)
                if args.heartbeat_file:
                    args.heartbeat_file.touch()
            except Exception as error:
                log.error("Sandbox worker cycle unavailable (%s)", type(error).__name__)
            stop.wait(1)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()

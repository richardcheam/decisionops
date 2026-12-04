"""Resumable, paired text runs of the pinned upstream retail simulator."""

import argparse
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import time
import tomllib
import traceback

from decisionops.llm.spend import RunSpend, SpendLimit, charge_nanos, model_catalog

ROOT = Path(__file__).resolve().parents[2]
POLICY = Path(__file__).with_name("protocol.toml")
ARMS = {"baseline": "llm_agent", "scaffold": "decisionops_retail"}


class Meter:
    """One bounded model request per upstream completion callback."""

    def __init__(self, completion, spend, catalog, models):
        self.completion = completion
        self.spend = spend
        self.catalog = catalog
        self.models = models
        self.calls = []
        self.simulation_key = ""
        self.exhausted = False

    def __call__(self, *, model, **kwargs):
        if model not in self.models:
            raise ValueError("This benchmark model has no authorized budget")
        identity = self.models[model]
        if identity not in self.catalog["models"]:
            raise ValueError("This benchmark model has no configured price")
        bound = 512
        maximum = charge_nanos(
            self.catalog, identity, self.catalog["models"][identity]["max_input_tokens"], bound
        )
        call_id = f"{self.simulation_key}:{len(self.calls)}"
        try:
            self.spend.reserve(call_id, maximum)
        except SpendLimit as error:
            if "already has a reservation" not in str(error):
                self.exhausted = True
            raise
        record = {
            "model": identity,
            "usage": None,
            "cost_nanos": None,
            "reserved_nanos": sum(maximum.values()),
        }
        self.calls.append(record)
        updated = {**kwargs, "max_tokens": bound, "num_retries": 0, "timeout": 35, "caching": False}
        if model.startswith("bedrock/"):
            updated["aws_region_name"] = self.catalog["region"]
        start = time.monotonic()
        try:
            response = self.completion(model=model, **updated)
            usage = response.usage
            charges = charge_nanos(
                self.catalog, identity, usage.prompt_tokens, usage.completion_tokens
            )
            record.update(
                usage={
                    "input_tokens": usage.prompt_tokens,
                    "output_tokens": usage.completion_tokens,
                },
                cost_nanos=charges,
            )
            self.spend.settle(call_id, charges)
            return response
        finally:
            record["elapsed_ms"] = round((time.monotonic() - start) * 1000)


def fixture_completion(*, model, **kwargs):
    """Terminate a real upstream conversation without reaching a provider."""
    from litellm import ModelResponse

    return ModelResponse(
        model=model,
        choices=[
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "###STOP###"},
            }
        ],
        usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--phase",
        choices=("smoke", "pilot", "probe", "full", "shadow-dev", "shadow-report"),
        required=True,
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--cap", default="3.00")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    protocol = tomllib.loads(POLICY.read_text())
    catalog = model_catalog(ROOT / "config/model_costs.toml")
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    os.environ.setdefault("LITELLM_LOG", "ERROR")
    os.environ.setdefault("TAU2_USE_LLM_CACHE", "false")
    from importlib.metadata import version

    from litellm import completion
    from loguru import logger
    from tau2.data_model.simulation import TextRunConfig
    from tau2.domains.retail.environment import get_tasks
    from tau2.evaluator.evaluator import EvaluationType
    from tau2.registry import registry
    from tau2.runner.batch import run_single_task
    from tau2.utils import llm_utils
    from tau2.utils.utils import DATA_DIR

    from evals.tau2.scaffold import factory, observe_simulation

    if version("tau2") != protocol["tag"].removeprefix("v"):
        raise ValueError("Install the pinned benchmark version")
    retail_data = DATA_DIR / "tau2/domains/retail"
    for filename, digest in protocol["retail_sha256"].items():
        if sha256((retail_data / filename).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Pinned retail input changed: {filename}")
    registry.register_agent_factory(factory, "decisionops_retail")
    logger.remove()
    all_tasks = sorted(get_tasks(protocol["split"]), key=lambda task: str(task.id))
    partition = json.loads(POLICY.with_name("partition.json").read_text())
    source = {
        str(item["id"]): item for item in json.loads((retail_data / "tasks.json").read_text())
    }
    lookup = {str(task.id): task for task in all_tasks}
    if set(partition["development"]) & set(partition["reporting"]):
        raise ValueError("Retail partitions overlap")
    if set(partition["development"] + partition["reporting"]) != set(lookup):
        raise ValueError("Retail partitions do not cover the pinned base split")
    for group in ("development", "reporting"):
        payload = json.dumps(
            [source[key] for key in partition[group]],
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        if sha256(payload.encode()).hexdigest() != partition[f"{group}_sha256"]:
            raise ValueError(f"Retail {group} partition changed")
    probe = [lookup[key] for key in partition["development"]]
    tasks = {
        "smoke": probe[:1],
        "pilot": probe[:2],
        "probe": probe,
        "shadow-dev": probe,
        "shadow-report": [lookup[key] for key in partition["reporting"]],
        "full": [lookup[key] for key in partition["reporting"]],
    }[args.phase]
    trials = protocol["full_trials"] if args.phase == "full" else 1
    shadow = args.phase.startswith("shadow-")
    arms = {"baseline": "llm_agent"} if shadow else ARMS
    if args.phase == "shadow-report":
        trials = 2
    from evals.tau2.shadow import expected_write

    agent_id, user_id = (
        catalog["selection"][protocol[key]] for key in ("agent_model_key", "user_model_key")
    )
    models = {"bedrock/converse/" + identity: identity for identity in (agent_id, user_id)}
    agent_model, user_model = "bedrock/converse/" + agent_id, "bedrock/converse/" + user_id
    evaluation = EvaluationType.ENV
    identity = {
        "upstream": protocol["commit"],
        "adapter": "shadow" if shadow else "v2",
        "model": agent_id,
        "user_model": user_id,
        "mode": evaluation.value,
        "phase": args.phase,
        "seed": protocol["seed"],
        "tasks": [str(task.id) for task in tasks],
        "trials": trials,
    }
    protocol_hash = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    print(
        json.dumps(
            {
                **identity,
                "planned_simulations": len(tasks) * trials * len(arms),
                "cap_usd": args.cap,
                "trace_volume": 0,
            }
        ),
        flush=True,
    )
    if args.dry_run:
        return
    if args.phase == "shadow-report":
        validation = ROOT / "results/m6b-shadow-consent-validation.jsonl"
        observations = [json.loads(line) for line in validation.read_text().splitlines()]
        positives = [row for row in observations if row["expected_write_in_pass"]]
        if not positives or not all(row["detected"] for row in positives):
            parser.error("Reporting split locked: saved consent validation failed")
        dev_file = ROOT / "results/m6b-shadow-dev.jsonl"
        from evals.tau2.scores import estimate

        dev = [json.loads(line) for line in dev_file.read_text().splitlines()]
        projection = estimate(dev, len(tasks) * trials)
        if projection is None or not 0 < projection < 10 or projection >= float(args.cap):
            parser.error("Reporting projection exceeds the approved spend cap")
    if args.phase == "probe":
        pilot = args.out.with_name("m6b-pilot.jsonl")
        observed = (
            [json.loads(line) for line in pilot.read_text().splitlines()] if pilot.exists() else []
        )
        if not any(row["arm"] == "scaffold" and row["reward"] is not None for row in observed):
            parser.error("Complete the scaffold's paid preflight before running the probe")
    if args.phase == "full":
        parser.error("Reporting tasks are frozen. Full scoring needs explicit owner approval.")
    if args.phase == "smoke":
        meter = None
        llm_utils.completion = fixture_completion
    else:
        if (
            os.environ.get("DECISIONOPS_BEDROCK_LIVE") != "1"
            or os.environ.get("AWS_REGION") != catalog["region"]
        ):
            parser.error("Enable the capped Bedrock run and configure the priced region")
        meter = Meter(
            completion, RunSpend(args.out.with_suffix(".sqlite"), args.cap), catalog, models
        )
        llm_utils.completion = meter

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("a+" if args.resume else "x+", encoding="utf-8") as output:
        fcntl.flock(output, fcntl.LOCK_EX | fcntl.LOCK_NB)
        output.seek(0)
        existing = [json.loads(line) for line in output]
        completed = {(row["id"], row["trial"], row["arm"]) for row in existing}
        if len(completed) != len(existing) or any(
            row["protocol"] != protocol_hash for row in existing
        ):
            raise ValueError("Cannot resume a different benchmark run")
        for index, task in enumerate(tasks):
            for trial in range(1, trials + 1):
                seed = protocol["seed"] + index * 4 + trial
                for arm, factory_name in arms.items():
                    key = (str(task.id), trial, arm)
                    if key in completed:
                        continue
                    if meter:
                        meter.simulation_key = f"{protocol_hash}:{key[0]}:{trial}:{arm}"
                        meter.calls = []
                    config = TextRunConfig(
                        domain=protocol["domain"],
                        task_split_name=protocol["split"],
                        agent=factory_name,
                        llm_agent=agent_model,
                        llm_user=user_model,
                        llm_args_agent={"temperature": protocol["agent_temperature"]},
                        llm_args_user={"temperature": protocol["user_temperature"]},
                        num_trials=1,
                        seed=seed,
                        max_concurrency=1,
                    )
                    record = {
                        "protocol": protocol_hash,
                        "id": key[0],
                        "trial": trial,
                        "arm": arm,
                        "seed": seed,
                        "phase": args.phase,
                        "evaluation": evaluation.value,
                        "category": sorted(
                            {action.name for action in (task.evaluation_criteria.actions or [])}
                        ),
                    }
                    started = time.monotonic()
                    try:
                        with observe_simulation(shadow=shadow) as captured:
                            result = run_single_task(
                                config, task, seed=seed, evaluation_type=evaluation
                            )
                        record.update(
                            reward=result.reward_info.reward if result.reward_info else None,
                            termination=result.termination_reason.value,
                            trajectory=result.model_dump(mode="json", exclude_none=True),
                        )
                    except Exception as error:
                        record.update(
                            reward=None,
                            termination=type(error).__name__,
                            traceback=[
                                {
                                    "file": Path(frame.filename).name,
                                    "line": frame.lineno,
                                    "function": frame.name,
                                }
                                for frame in traceback.extract_tb(error.__traceback__)
                            ],
                        )
                    simulation = captured[0] if captured else None
                    if simulation and shadow:
                        expected = source[key[0]]["evaluation_criteria"]["actions"] or []
                        for write in simulation.audit:
                            write["expected"] = expected_write(
                                write["tool"], write.pop("arguments"), expected
                            )
                    record.update(
                        transcript=[
                            message.model_dump(mode="json", exclude_none=True)
                            for message in simulation.trajectory
                        ]
                        if simulation
                        else [],
                        writes=simulation.audit if simulation else [],
                        calls=meter.calls if meter else [],
                        elapsed_ms=round((time.monotonic() - started) * 1000),
                    )
                    output.write(json.dumps(record) + "\n")
                    output.flush()
                    os.fsync(output.fileno())
                    print(
                        f"{key[0]} {arm} trial {trial}: {record['termination']} reward={record['reward']}",
                        flush=True,
                    )
                    if meter and meter.exhausted:
                        raise SpendLimit("Stopped at the paid run cap")


if __name__ == "__main__":
    main()

"""Feed the database scorer the calls that reached the simulator, keeping raw transcripts."""

import argparse
import json
from pathlib import Path

from pydantic import TypeAdapter
from tau2.data_model.message import Message, ToolMessage
from tau2.domains.retail.environment import get_environment, get_tasks
from tau2.evaluator.evaluator_env import EnvironmentEvaluator


def replay_view(messages, mutations):
    applied = {entry["call_id"]: entry for entry in mutations}
    blocked = {
        message.id
        for message in messages
        if isinstance(message, ToolMessage)
        and message.error
        and (message.content or "").startswith(
            ("Write blocked:", "Call blocked:", "Invalid tool or arguments.")
        )
    }
    blocked.update(entry["call_id"] for entry in mutations if entry.get("denied"))
    for message in messages:
        if isinstance(message, ToolMessage) and message.id in blocked:
            continue
        if getattr(message, "tool_calls", None):
            calls = [
                call.model_copy(update={"arguments": applied[call.id]["dispatched_arguments"]})
                if "dispatched_arguments" in applied.get(call.id, {})
                else call
                for call in message.tool_calls
                if call.id not in blocked
            ]
            if not calls and not message.content:
                continue
            message = message.model_copy(update={"tool_calls": calls or None})
        yield message


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--infile", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.infile.read_text().splitlines()]
    allowed = json.loads(Path(__file__).with_name("partition.json").read_text())["development"]
    if any(row["id"] not in allowed for row in rows):
        parser.error("Only development transcripts may be replayed")
    tasks = {str(task.id): task for task in get_tasks("base") if str(task.id) in allowed}
    messages = TypeAdapter(list[Message])
    with args.out.open("x", encoding="utf-8") as output:
        for row in rows:
            if row["arm"] == "scaffold" and (
                row.get("reward") is not None
                or any(frame["file"] == "evaluator_env.py" for frame in row.get("traceback", []))
            ):
                old_reward = row.get("reward")
                filtered = replay_view(messages.validate_python(row["transcript"]), row["writes"])
                reward = EnvironmentEvaluator.calculate_reward(
                    get_environment, tasks[row["id"]], list(filtered)
                )
                row["original_replay_reward"] = old_reward
                row["reward"] = reward.reward
                if row.get("trajectory"):
                    row["trajectory"]["reward_info"] = reward.model_dump(mode="json")
                elif row["transcript"]:
                    content = row["transcript"][-1].get("content") or ""
                    if "###STOP###" in content or "###OUT-OF-SCOPE###" in content:
                        row["termination"] = "user_stop"
            output.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main()

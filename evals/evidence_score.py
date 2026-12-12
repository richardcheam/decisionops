"""Run resumable synthetic carrier evidence evaluation and render field accuracy."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import time

EVALUATION_PROTOCOL = "transcription-v3"
# The order address lives in code, never in the prompt: the model transcribes, code compares.
SLIP_ORDER_ADDRESS = "17 rue des Bleuets"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evidence_report import summarize  # noqa: E402

from decisionops.agents.observability import configured_tracer  # noqa: E402
from decisionops.domain.address_check import compare  # noqa: E402
from decisionops.domain.model_evidence import read_carrier_note  # noqa: E402
from decisionops.domain.visual_evidence import read_visual_evidence  # noqa: E402
from decisionops.llm.bedrock import BedrockEvidenceModel  # noqa: E402
from decisionops.llm.spend import RunSpend, charge_nanos, model_catalog  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=ROOT / "data/commerce/evidence-v1")
    parser.add_argument("--split", choices=("dev", "heldout"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cap", default="3.00")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--vision-only", action="store_true", help="Skip OCR explicitly for image comparability"
    )
    parser.add_argument(
        "--pace",
        type=float,
        default=35,
        help="Minimum seconds between calls to the same vision profile",
    )
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--show-estimated-cost", action="store_true")
    args = parser.parse_args()
    if args.summary:
        summarize(
            [json.loads(line) for line in args.out.read_text().splitlines()],
            show_estimated_cost=args.show_estimated_cost,
        )
        return
    if not args.split or os.environ.get("DECISIONOPS_BEDROCK_LIVE") != "1":
        parser.error("Live execution requires --split and DECISIONOPS_BEDROCK_LIVE=1")

    os.environ.setdefault("LANGFUSE_EVAL_SAMPLE_RATE", "0.1")
    catalog = model_catalog(ROOT / "config/model_costs.toml")
    selection = catalog["selection"]
    small = selection["default_small"]
    fixtures = [
        json.loads(line) for line in (args.fixtures / "labels.jsonl").read_text().splitlines()
    ]
    pairs = [
        (row, model)
        for row in fixtures
        if row["split"] == args.split
        for model in ([small] if row["kind"] == "note" else selection["vision_candidates"])
    ]
    maximum = sum(
        sum(
            charge_nanos(catalog, model, catalog["models"][model]["max_input_tokens"], 512).values()
        )
        for _, model in pairs
    )
    slips = sum(row["kind"] == "slip" for row, _ in pairs) if not args.vision_only else 0
    maximum += slips * sum(
        charge_nanos(catalog, small, catalog["models"][small]["max_input_tokens"], 512).values()
    )
    tracer = configured_tracer()
    print(
        f"{len(pairs)} rows, up to {len(pairs) + slips} calls, worst-case catalog estimate ${maximum / 1e9:.4f}, run cap ${args.cap}",
        flush=True,
    )
    print(
        f"Tracing {'sample rate ' + os.environ['LANGFUSE_EVAL_SAMPLE_RATE'] if tracer.enabled else 'off'}",
        flush=True,
    )
    for row, _ in pairs:
        if row["kind"] != "note":
            digest = hashlib.sha256((args.fixtures / row["image"]).read_bytes()).hexdigest()
            if digest != row["sha256"]:
                raise ValueError(f"Fixture changed: {row['id']}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("a+" if args.resume else "x+", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stream.seek(0)
        existing = [json.loads(line) for line in stream]
        allowed = {(row["id"], model) for row, model in pairs}
        completed = {(row["id"], row["model"]) for row in existing}
        if (
            len(existing) != len(completed)
            or not completed <= allowed
            or any(
                row.get("vision_only") != args.vision_only
                or row.get("protocol") != EVALUATION_PROTOCOL
                for row in existing
            )
        ):
            raise ValueError("Saved results do not match this evaluation split")
        spend = RunSpend(args.out.with_suffix(".sqlite"), args.cap)
        run_id = hashlib.sha256(str(args.out.resolve()).encode()).hexdigest()[:16]
        last_vision_call = {}
        for index, (row, model_id) in enumerate(pairs):
            if (row["id"], model_id) in completed:
                continue
            if row["kind"] != "note":
                remaining = args.pace - (time.monotonic() - last_vision_call.get(model_id, 0))
                if remaining > 0:
                    time.sleep(remaining)
                last_vision_call[model_id] = time.monotonic()
            calls = []
            started = time.monotonic()

            def make_model(identity, kind):
                adapter = BedrockEvidenceModel(
                    identity,
                    catalog,
                    spend,
                    f"{run_id}-{index}-{kind}",
                    tracer=tracer,
                    capture_raw=True,
                )
                calls.append(adapter)
                return adapter

            record = {
                "id": row["id"],
                "model": model_id,
                "kind": row["kind"],
                "labels": row["labels"],
                "findings": [],
                "vision_only": args.vision_only,
                "protocol": EVALUATION_PROTOCOL,
            }
            try:
                model = make_model(model_id, "main")
                if row["kind"] == "note":
                    record["findings"] = read_carrier_note(
                        model, row["text"], source_id=row["id"], threshold=0.8
                    )
                    record["method"] = "text"
                else:
                    record.update(
                        read_visual_evidence(
                            args.fixtures / row["image"],
                            row["kind"],
                            source_id=row["id"],
                            threshold=0.8,
                            vision=model,
                            text_model=make_model(small, "ocr")
                            if row["kind"] == "slip" and not args.vision_only
                            else None,
                        )
                    )
                if row["kind"] == "slip":
                    # Comparison in code, from the transcription only. "unknown" counts as wrong.
                    text = next(
                        (f["value"] for f in record["findings"] if f["field"] == "address_text"),
                        None,
                    )
                    verdict = compare(SLIP_ORDER_ADDRESS, None, text) if text else "unknown"
                    record["derived"] = {
                        "address_match": {"match": True, "mismatch": False}.get(verdict)
                    }
                record["outcome"] = "ok"
            except Exception as error:
                record["outcome"] = type(error).__name__
                if hasattr(error, "errors"):
                    record["validation_errors"] = [
                        {"location": item["loc"], "type": item["type"]}
                        for item in error.errors(include_input=False, include_context=False)
                    ]
                elif isinstance(error, ValueError):
                    record["value_error"] = str(error)[:200]
            record.update(
                elapsed_ms=round((time.monotonic() - started) * 1000),
                calls=[
                    {
                        "model": call.model,
                        "usage": call.latest_usage,
                        "cost_nanos": call.latest_cost,
                        "raw_text": call.raw_text,
                        "stop_reason": call.stop_reason,
                    }
                    for call in calls
                    if call.attempted
                ],
            )
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
            print(
                f"{index + 1}/{len(pairs)} {row['id']} {model_id}: {record['outcome']}", flush=True
            )
    if tracer.enabled:
        tracer.flush(timeout=5)
        tracer.sink.client.flush()


if __name__ == "__main__":
    main()

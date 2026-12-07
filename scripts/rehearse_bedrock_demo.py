"""Exercise the recording scenarios against the running, isolated local Compose demo."""

import argparse
import base64
import json
from pathlib import Path
import subprocess
from time import monotonic, sleep
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
PHOTOS = ROOT / "data/commerce/evidence-v1"
DEFAULT_PASSWORD = "12345"


class Demo:
    def __init__(self, port, project):
        if not project.startswith("decisionops-m14"):
            raise ValueError("Use an isolated decisionops-m14 project for the rehearsal")
        self.origin = f"http://127.0.0.1:{port}"
        self.compose = ["docker", "compose", "--env-file", "/dev/null", "-p", project]
        self.http = httpx.Client(base_url=self.origin, timeout=90, trust_env=False)

    def call(self, path, body=None, customer=None):
        auth = (customer or "visitor", DEFAULT_PASSWORD)
        request = (
            self.http.get(path, auth=auth)
            if body is None
            else self.http.post(path, auth=auth, json=body, headers={"Origin": self.origin})
        )
        if not request.is_success:
            raise ValueError(f"{request.status_code} on {path}")
        return request.json()

    def stats(self):
        raw = subprocess.check_output(
            self.compose
            + [
                "exec",
                "-T",
                "database",
                "psql",
                "-U",
                "database",
                "-d",
                "database",
                "-Atqc",
                "SELECT coalesce(sum(charged_nanos),0), "
                "coalesce(sum(reserved_nanos) FILTER (WHERE charged_nanos IS NULL),0), "
                "count(*) FILTER (WHERE provider_status='available') "
                "FROM commerce_public_model_budget",
            ],
            cwd=ROOT,
            text=True,
        )
        return list(map(int, raw.strip().split("|")))

    def order(self, number):
        rows = self.call("/api/orders")
        return next(row for row in rows if row["display_number"] == f"#FR-{number}")

    def case(self, number, create=False):
        order = self.order(number)
        matches = [row for row in self.call("/api/cases") if row["order_id"] == order["id"]]
        if not matches and create:
            return self.call(
                "/api/cases",
                {
                    "order_id": order["id"],
                    "shipment_id": order["shipments"][0]["id"],
                    "items": {line["variant_id"]: line["quantity"] for line in order["lines"]},
                },
            )
        return matches[0] if matches else None

    def detail(self, case):
        return self.call("/api/cases/" + case["id"])

    def wait(self, case, states, limit=90):
        stop = monotonic() + limit
        while monotonic() < stop:
            row = self.detail(case)
            if row["status"] in states:
                return row
            sleep(1)
        raise TimeoutError(f"Case did not reach {sorted(states)}. Last state={row['status']}")

    def investigate(self, case):
        detail = self.detail(case)
        self.call(
            "/api/cases/" + case["id"] + "/shipment-investigation",
            {
                "report": "Check the saved order and shipment records.",
                "request_id": uuid4().hex,
                "expected_generation": detail["generation"],
            },
        )

    def approve(self, row, *, execute=True):
        proposal = row["proposal"]
        assert proposal and row["approval"] is None
        path = "/api/cases/" + row["id"]
        result = self.call(
            path + "/review",
            {
                "proposal_id": proposal["id"],
                "content_hash": proposal["content_hash"],
                "generation": row["generation"],
                "decision": "approve",
            },
        )
        assert self.detail(row)["operation"] is None
        if execute:
            self.call(path + "/execute", {"operation_id": result["approval"]["operation_id"]})
            final = self.wait(row, {"executed"})
            assert final["operation"]["status"] == "verified"

    def lyon(self):
        order = self.order(10501)
        customer = "camille"
        conversation = self.call("/customer-api/conversations", {}, customer)
        path = "/customer-api/conversations/" + conversation["id"]
        self.call(
            path + "/select",
            {
                "order_id": order["id"],
                "shipment_id": order["shipments"][0]["id"],
            },
            customer,
        )
        report = self.call(
            path + "/messages",
            {
                "message": "My parcel never arrived. Please report it missing.",
                "request_id": uuid4().hex,
            },
            customer,
        )
        case = self.case(10501)
        assert case and case["id"] == report["case_id"]
        self.investigate(case)
        self.approve(self.wait(case, {"awaiting_review"}))
        assert self.call("/customer-api/cases/" + case["id"], customer=customer)[
            "replacement_created"
        ]
        return {"outcome": "verified_replacement"}

    def sweep(self):
        assert self.case(10522) is None
        subprocess.run(
            self.compose
            + [
                "exec",
                "-T",
                "api",
                "python",
                "-m",
                "decisionops.store.recording_seed",
                "--arm-loss",
            ],
            cwd=ROOT,
            check=True,
        )
        self.call("/api/operations/sweep", {})
        case = self.case(10522)
        assert case
        customer = self.call("/customer-api/notifications", customer="alex")
        assert "10522" in json.dumps(customer) and "noticed a problem" in json.dumps(customer)
        self.wait(case, {"awaiting_review"})
        return {"outcome": "detected_before_contact"}

    def conflict(self):
        case = self.case(10508)
        row = self.detail(case)
        path = "/api/cases/" + case["id"]
        note = next(
            event
            for event in row["delivery"]["carrier_events"]
            if event.get("original", {}).get("note")
        )
        note_result = self.call(
            path + "/carrier-note-findings",
            {
                "source_id": note["id"],
                "generation": row["generation"],
            },
        )
        photo = PHOTOS / "dev-slip-1.png"
        result = self.call(
            path + "/visual-evidence",
            {
                "format": "png",
                "kind": "slip",
                "encoded": base64.b64encode(photo.read_bytes()).decode(),
                "generation": self.detail(case)["generation"],
            },
        )
        self.investigate(case)
        row = self.wait(case, {"needs_review", "blocked", "needs_manager_review", "review"})
        assert row["proposal"] is None
        public = self.call("/customer-api/cases/" + case["id"], customer="yanis")
        assert not public["replacement_created"]
        return {
            "outcome": "needs_staff",
            "image_method": result["method"],
            "note_output": bool(note_result),
        }

    def mode(self, mode, reason=None):
        previous = self.call("/api/approval-policy")["policy"]
        self.call(
            "/api/approval-policy",
            {
                "mode": mode,
                "rules": {**previous["rules"], "undo_minutes": 1},
                "expected_version": previous["version"],
                "override_reason": reason,
            },
        )

    def shadow(self):
        self.mode("shadow")
        for number in (10503, 10504):
            case = self.case(number)
            self.investigate(case)
            self.approve(self.wait(case, {"awaiting_review"}), execute=False)
        shadow = self.call("/api/approval-policy")["shadow"]["statistics"]
        assert shadow["reviewed"] >= 2
        self.mode("on", "Isolated fictional recording rehearsal")
        case = self.case(10521, create=True)
        self.investigate(case)
        self.wait(case, {"approved", "executed"}, limit=45)
        outcome = self.wait(case, {"executed"}, limit=105)
        assert outcome["operation"]["status"] == "verified"
        self.mode("off")
        return {"outcome": "shadow_and_policy_confirmation", "compared": shadow["reviewed"]}

    def difficult(self):
        case = self.case(10513, create=True)
        path = "/api/cases/" + case["id"]
        photo = PHOTOS / "dev-damage-0.png"
        vision = self.call(
            path + "/visual-evidence",
            {
                "format": "png",
                "kind": "damage",
                "encoded": base64.b64encode(photo.read_bytes()).decode(),
                "generation": self.detail(case)["generation"],
            },
        )
        self.call(
            path + "/resolution-verification",
            {
                "generation": self.detail(case)["generation"],
                "claim_type": "damaged",
                "photo_reference": vision["source_id"],
            },
        )
        options = self.call(path + "/resolution-options")
        assert len(options["options"]) >= 2, options.keys()
        action = options["options"][0]["action"]
        proposal = self.call(
            path + "/resolution-proposal",
            {
                "generation": options["generation"],
                "action": action,
            },
        )
        self.approve(self.detail(proposal))
        return {"outcome": "verified_human_choice", "actions": len(options["options"])}

    def _runtime_probe(self, program):
        subprocess.run(
            self.compose + ["exec", "-T", "api", "python", "-"],
            input=program,
            cwd=ROOT,
            text=True,
            check=True,
        )

    def policy(self):
        before = self.stats()[2]
        # The probe loads MiniLM in a second process under the API's memory cap.
        # Release the API process's model cache before loading the test selector.
        subprocess.run(self.compose + ["restart", "api"], cwd=ROOT, check=True)
        self._runtime_probe("""
from datetime import date
from decisionops.llm.policy_models import PolicyModelSettings
from decisionops.llm.public_bedrock import control_engine
from decisionops.store.policy_search import _titan_policy_search
with control_engine().connect() as connection:
    clauses = _titan_policy_search(
        connection,
        "What is the store's maximum replacement quantity for a confirmed loss?",
        dict(store_id="demo-store", language="en", as_of=date.today(), policy_version=None, limit=5),
        PolicyModelSettings.from_env(),
    )
assert clauses and all(clause.store_id == 'demo-store' for clause in clauses)
""")
        assert self.stats()[2] == before + 1
        return {"outcome": "metered_titan_citation"}

    def large(self):
        before = self.stats()[2]
        self._runtime_probe("""
from decisionops.llm.public_bedrock import PublicBedrockModel
from decisionops.agents.observability import configured_tracer
schema = {"type":"object", "properties":{"available":{"enum":["yes"]}}, "required":["available"]}
result = PublicBedrockModel("large").extract_json(
    "The fictional parcel is available. Reply with the required available field.", {}, schema,
)
assert result == {"available":"yes"}
tracer = configured_tracer()
if tracer.enabled:
    tracer.flush(3)
    tracer.sink.client.flush()
""")
        assert self.stats()[2] == before + 1
        return {"outcome": "metered_devstral_provider_probe"}

    def recovery(self):
        case = self.case(10522)
        detail = self.detail(case)
        if detail["status"] == "awaiting_review":
            self.approve(detail)
        assert self.call("/customer-api/cases/" + case["id"], customer="alex")[
            "replacement_created"
        ]
        path = "/api/cases/" + case["id"] + "/carrier-claim"
        draft = self.call(path)["draft"]
        result = self.call(path, {"content_hash": draft["content_hash"]})
        assert result["receipt"]["status"] == "accepted"
        return {"outcome": "fictional_claim_accepted"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18146)
    parser.add_argument("--project", default="decisionops-m14")
    parser.add_argument("--records", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--only",
        nargs="+",
        choices=("lyon", "sweep", "conflict", "shadow", "difficult", "recovery", "policy", "large"),
    )
    args = parser.parse_args()
    demo = Demo(args.port, args.project)
    assert demo.call("/api/session")["mode"] == "bedrock"
    if args.records.exists() and not args.resume:
        parser.error("Use --resume to preserve existing evidence, or choose a new output file")
    completed = set()
    if args.records.exists():
        completed = {
            row["scenario"]
            for row in map(json.loads, args.records.read_text().splitlines())
            if row["status"] == "pass"
        }
    failures = 0
    with args.records.open("a") as out:
        for name in args.only or (
            "lyon",
            "sweep",
            "conflict",
            "shadow",
            "difficult",
            "recovery",
            "policy",
            "large",
        ):
            if name in completed:
                continue
            before, started = demo.stats(), monotonic()
            try:
                result = getattr(demo, name)()
                row = {"status": "pass", **result}
            except (
                AssertionError,
                KeyError,
                ValueError,
                TimeoutError,
                StopIteration,
                httpx.HTTPError,
                subprocess.CalledProcessError,
            ) as error:
                failures += 1
                row = {"status": "fail", "error": type(error).__name__, "detail": str(error)}
            charged, held, calls = (a - b for a, b in zip(demo.stats(), before, strict=True))
            row.update(
                scenario=name,
                elapsed_seconds=round(monotonic() - started, 3),
                charged_nanos=charged,
                held_delta_nanos=held,
                successful_calls=calls,
            )
            record = json.dumps(row)
            print(record, flush=True)
            out.write(record + "\n")
            out.flush()
    raise SystemExit(bool(failures))


if __name__ == "__main__":
    main()

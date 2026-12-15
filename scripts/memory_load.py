"""Measure memory on the production Compose stack while it does everything the live site does.

Run by the public rehearsal through its hook (`deploy/production/memory-load.sh`), against the
disposable stack it builds from the release images. It samples `docker stats` for every container of
that Compose project while it drives, in phases:

  idle         nothing happens
  visitors     up to eight visitor sandboxes (the admission cap) each run the Copilot story over HTTPS:
               attention, investigate FR-10501, approve, confirm, the lost-parcel batch, a policy question
  mcp-intake   keyed MCP calls (investigate, batch) and signed helpdesk intake on the owner's showcase store
  photos       three worst-case photos (25 megapixels, just under the upload limit) through the real
               upload sanitiser inside the showcase API container, and a vision-model client import
  reranker     the policy reranker (ONNX cross-encoder) scoring passages in the shared reranker service (called from the API container)
  burst        all of the above at the same moment
  cooldown     idle again
  unloaded     after the reranker service's idle period (--unload-wait seconds, default 330)

No model is called: the rehearsal has no Bedrock credentials, so specialists fall back to rules. A
model call adds a short HTTPS request to AWS, not memory (the Bedrock client is imported either way).

Standard library only, so it runs in a bare Ubuntu container with python3.
"""

import argparse
import csv
import hashlib
import hmac
import http.cookiejar
import json
import re
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

UNITS = {
    "b": 1,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
}


def to_bytes(text):
    number, unit = re.match(r"([\d.]+)\s*([A-Za-z]+)", text.strip()).groups()
    return int(float(number) * UNITS[unit.lower()])


def sh(*args, check=True, stdin=None, timeout=300):
    done = subprocess.run(args, capture_output=True, text=True, input=stdin, timeout=timeout)
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(args[:4])}: {done.stderr.strip()[-400:]}")
    return done.stdout


class Stack:
    def __init__(self, project):
        self.project = project

    def container(self, service):
        out = sh(
            "docker", "ps", "-q",
            "--filter", f"label=com.docker.compose.project={self.project}",
            "--filter", f"label=com.docker.compose.service={service}",
        ).split()  # fmt: skip
        if not out:
            raise RuntimeError(f"No running container for {service}")
        return out[0]

    def names(self, everything=False):
        filters = (
            [] if everything else ["--filter", f"label=com.docker.compose.project={self.project}"]
        )
        return sh("docker", "ps", "--format", "{{.Names}}", *filters).split()


class Sampler(threading.Thread):
    """`docker stats` for the project's containers, plus the VM's own memory, every ~second."""

    def __init__(self, stack, path, probe):
        super().__init__(daemon=True)
        self.stack, self.path, self.probe = stack, path, probe
        self.stop_event = threading.Event()

    def run(self):
        with open(self.path, "w", newline="") as handle:
            out = csv.writer(handle)
            out.writerow(["epoch", "container", "mem_bytes", "limit_bytes", "cpu_percent"])
            while not self.stop_event.is_set():
                names = self.stack.names(
                    everything=True
                )  # other stacks count towards the VM's memory
                stamp = round(time.time(), 2)
                try:
                    rows = sh(
                        "docker", "stats", "--no-stream", "--format",
                        "{{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}", *names,
                    )  # fmt: skip
                    for line in rows.splitlines():
                        name, usage, cpu = line.split("\t")
                        used, limit = usage.split("/")
                        out.writerow([stamp, name, to_bytes(used), to_bytes(limit), cpu.strip("%")])
                    meminfo = sh("docker", "exec", self.probe, "cat", "/proc/meminfo", check=False)
                    values = {
                        k: int(v.split()[0]) * 1024
                        for k, v in (m.split(":", 1) for m in meminfo.splitlines())
                    }
                    if values:
                        out.writerow(
                            [
                                stamp,
                                "_vm_total_used",
                                values["MemTotal"] - values["MemAvailable"],
                                values["MemTotal"],
                                0,
                            ]
                        )
                except Exception as problem:  # a container may be restarting; keep sampling
                    print("sample skipped:", problem, file=sys.stderr)
                handle.flush()


class Phases:
    def __init__(self, path):
        self.path, self.rows = path, []

    def mark(self, name):
        self.rows.append((round(time.time(), 2), name))
        print(f"== {name}", flush=True)
        self.path.write_text("epoch,phase\n" + "".join(f"{e},{n}\n" for e, n in self.rows))


class Client:
    def __init__(self, base, ca):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        context = ssl.create_default_context(cafile=ca)
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(self.jar),
        )

    def call(self, method, path, body=None, headers=None, timeout=60):
        data = None if body is None else json.dumps(body).encode()
        head = {"Origin": self.base, "Content-Type": "application/json", **(headers or {})}
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=head)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as problem:
            raise RuntimeError(
                f"{method} {path} -> {problem.code} {problem.read()[:160]!r}"
            ) from None
        return json.loads(raw) if raw else {}


def find(cards, kind):
    return next((c for c in cards if c.get("type") == kind), None)


def visitor_story(base, ca, results, index, order="FR-10501", sessions=None):
    """One visitor: the Copilot story, as the browser does it. A second story reuses the visitor's
    session (the demo admits eight sandboxes and rate-limits new sessions, as the live site does)."""
    try:
        me = sessions.get(index) if sessions is not None else None
        if me is None:
            me = Client(base, ca)
            me.call("POST", "/demo-api/session", {})
            if sessions is not None:
                sessions[index] = me
        chat = me.call("POST", "/api/conversations", {})["id"]

        def say(text):
            return me.call(
                "POST",
                f"/api/conversations/{chat}/copilot",
                {"message": text, "request_id": uuid.uuid4().hex},
            )

        say("What needs my attention today?")
        reply = say(f"Investigate {order}")
        case_id = next(c["case_id"] for c in reply["cards"] if "case_id" in c)
        proposal = None
        for _ in range(60):
            cards = me.call("GET", f"/api/copilot/cases/{case_id}")["cards"]
            proposal = find(cards, "proposal")
            if proposal:
                break
            time.sleep(1.5)
        if not proposal:
            raise RuntimeError("no proposal appeared")
        me.call("POST", f"/api/cases/{case_id}/review", {
            "generation": proposal["generation"], "proposal_id": proposal["proposal_id"],
            "content_hash": proposal["content_hash"], "decision": "approve",
        })  # fmt: skip
        for _ in range(40):
            proposal = find(me.call("GET", f"/api/copilot/cases/{case_id}")["cards"], "proposal")
            if proposal.get("operation_id"):
                break
            time.sleep(1)
        me.call("POST", f"/api/cases/{case_id}/execute", {"operation_id": proposal["operation_id"]})
        created = False
        for _ in range(40):
            created = find(me.call("GET", f"/api/copilot/cases/{case_id}")["cards"], "proposal")[
                "created"
            ]
            if created:
                break
            time.sleep(1.5)
        batch = find(say("Handle the simple lost-parcel cases")["cards"], "batch")
        for _ in range(25):
            if batch and batch.get("batch_id"):
                batch = me.call("GET", f"/api/copilot/batches/{batch['batch_id']}")
                if batch.get("needs_you") or batch.get("ready") or batch.get("finished"):
                    break
            time.sleep(2)
        say("What does the policy say about lost parcels?")
        say("Reply to the customers and file the carrier claim")
        results[index] = {"ok": True, "replacement_created": bool(created)}
    except Exception as problem:  # recorded, never hidden
        results[index] = {"ok": False, "error": str(problem)[:300]}


def mcp_call(base, ca, key, name, arguments, call_id=1):
    client = Client(base, ca)
    body = {
        "jsonrpc": "2.0",
        "id": call_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    reply = client.call(
        "POST",
        "/mcp",
        body,
        {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"},
        timeout=90,
    )
    return reply.get("result", {})


def mcp_story(base, ca, key, intake, results, index):
    ok = 0
    orders = ["FR-10502", "FR-10503", "FR-10504", "FR-10505", "FR-10506", "FR-10507"]
    try:
        for order in orders[index % 2 :: 2]:
            result = mcp_call(base, ca, key, "investigate_case", {"order": order})
            ok += 0 if result.get("isError") else 1
            mcp_call(base, ca, key, "get_case", {"order": order})
        result = mcp_call(base, ca, key, "prepare_batch", {})
        ok += 0 if result.get("isError") else 1
        mcp_call(base, ca, key, "get_attention_summary", {})
        for number in range(6):
            body = json.dumps({
                "event_id": f"mem-{index}-{number}-{uuid.uuid4().hex[:6]}",
                "order": f"FR-105{13 + number % 3}",
                "text": "My parcel never arrived. Please report it missing.",
            })  # fmt: skip
            stamp = str(int(time.time()))
            signature = hmac.new(
                intake["signing_secret"].encode(), f"{stamp}.{body}".encode(), hashlib.sha256
            ).hexdigest()
            client = Client(base, ca)
            request = urllib.request.Request(
                base + "/api/v1/intake/messages", data=body.encode(), method="POST",
                headers={"Content-Type": "application/json", "X-DecisionOps-Key": intake["id"],
                         "X-DecisionOps-Timestamp": stamp, "X-DecisionOps-Signature": f"v1={signature}"},
            )  # fmt: skip
            with client.opener.open(request, timeout=60) as response:
                ok += 1 if response.status == 200 else 0
        results[index] = {"ok": True, "accepted": ok}
    except Exception as problem:
        results[index] = {"ok": False, "error": str(problem)[:300], "accepted": ok}


RSS = """
def rss():
    for line in open("/proc/self/status"):
        if line.startswith("VmRSS"):
            return round(int(line.split()[1]) / 1024)
"""

PHOTO_SCRIPT = (
    RSS
    + r"""
import io, resource, time
from PIL import Image
from decisionops.domain.evidence_images import sanitize, MAX_UPLOAD_BYTES
import boto3  # the vision-model client is part of the API process either way
before = rss()
def photo(side):
    # a smooth gradient compresses well, so a 25 megapixel image stays under the 5 MB upload limit
    image = Image.linear_gradient("L").resize((side, side)).convert("RGB")
    out = io.BytesIO(); image.save(out, "JPEG", quality=60)
    return out.getvalue()
data = photo(5000)
assert len(data) < MAX_UPLOAD_BYTES, len(data)
start = time.time(); done = 0
while time.time() - start < DURATION:
    for _ in range(3):  # a report may carry three photos
        sanitize(data); done += 1
print({"photos": done, "pixels": 25_000_000, "bytes_each": len(data), "rss_before_mib": before,
       "process_peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)})
"""
)

RERANK_SCRIPT = (
    RSS
    + r"""
import resource, time
from decisionops.llm.policy_models import remote_policy_selector
before = rss()  # the app's modules are loaded; the model lives in the reranker service
contract, ranker = remote_policy_selector("http://reranker:8780")  # also checks the pinned digests
loaded = rss()
passages = ["Maison Paris may replace items from a paid, fully shipped order when carrier evidence confirms the parcel was lost."] * 5  # the frozen protocol reranks five candidates
start = time.time(); scored = 0
while time.time() - start < DURATION:
    ranker.score("Can a lost parcel be replaced?", passages); scored += len(passages)
print({"passages_scored": scored, "rss_before_model_mib": before, "rss_model_loaded_mib": loaded, "rss_after_scoring_mib": rss(),
       "process_peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)})
"""
)


def exec_script(stack, service, script, duration, out):
    def run():
        try:
            text = f"DURATION = {duration}\n" + script
            out[service + ":" + ("photos" if "sanitize" in script else "reranker")] = sh(
                "docker",
                "exec",
                "-i",
                stack.container(service),
                "python",
                "-B",
                "-",
                stdin=text,
                timeout=duration + 120,
            ).strip()
        except Exception as problem:
            out[service + ":error"] = str(problem)[:300]

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def run_threads(targets):
    threads = [threading.Thread(target=t) for t in targets]
    for t in threads:
        t.start()
    return threads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--ca", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--unload-wait", type=int, default=330)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--visitors",
        type=int,
        default=7,
        help="the demo admits eight; the rehearsal itself holds one",
    )
    parser.add_argument(
        "--model-dir",
        type=Path,
        help="directory with tokenizer.json and onnx/model_quint8_avx2.onnx",
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    stack = Stack(args.project)
    phases = Phases(args.out / "phases.csv")

    # Keys for the owner's showcase store, issued on the server as the runbook says.
    showcase = stack.container("showcase-api")

    def issue(*words):
        return json.loads(
            sh(
                "docker",
                "exec",
                showcase,
                "python",
                "-B",
                "-m",
                "decisionops.store.showcase",
                *words,
            )
        )

    agent_key = issue("issue-agent-key", "--label", "memory", "--investigate", "--daily", "100")[
        "secret"
    ]
    intake = issue("issue-intake-key", "--label", "memory")

    # The reranker's two pinned files go into the API container's model volume, as in the runbook.
    reranker = False
    if args.model_dir and (args.model_dir / "tokenizer.json").exists():
        image = sh(
            "docker", "inspect", "--format", "{{.Config.Image}}", stack.container("api")
        ).strip()
        volume = f"{args.project}_policy_models"
        holder = sh(
            "docker",
            "create",
            "--user",
            "0:0",
            "-v",
            f"{volume}:/models",
            "--entrypoint",
            "true",
            image,
        ).strip()
        try:
            sh(
                "docker",
                "cp",
                str(args.model_dir / "tokenizer.json"),
                f"{holder}:/models/tokenizer.json",
            )
            sh("docker", "cp", str(args.model_dir / "onnx"), f"{holder}:/models/onnx")
        finally:
            sh("docker", "rm", holder, check=False)
        # The service started with an empty volume ("no_model"); restart it to pick the files up.
        sh("docker", "restart", stack.container("reranker"))
        for _ in range(60):
            health = sh(
                "docker",
                "exec",
                stack.container("reranker"),
                "python",
                "-c",
                "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8780/health').read().decode())",
                check=False,
            )
            if '"status":"ready"' in health.replace(" ", ""):
                break
            time.sleep(1)
        else:
            raise SystemExit("The reranker service did not become ready")
        reranker = True

    # A tiny probe container reports the VM's /proc/meminfo (what the whole host would show).
    probe = f"memprobe-{args.project}"
    sh("docker", "rm", "-f", probe, check=False)
    sh(
        "docker",
        "run",
        "-d",
        "--name",
        probe,
        "--entrypoint",
        "sleep",
        "decisionops-rehearsal-web:local",
        "3600",
    )
    sampler = Sampler(stack, args.out / "samples.csv", probe)
    sampler.start()
    outputs, visitors, mcp = {}, {}, {}
    try:
        phases.mark("idle")
        time.sleep(12)

        phases.mark("visitors")
        sessions = {}
        threads = run_threads(
            [
                lambda i=i: visitor_story(args.url, args.ca, visitors, i, "FR-10501", sessions)
                for i in range(args.visitors)
            ]
        )
        for t in threads:
            t.join()

        phases.mark("mcp-intake")
        threads = run_threads(
            [lambda i=i: mcp_story(args.url, args.ca, agent_key, intake, mcp, i) for i in range(4)]
        )
        for t in threads:
            t.join()

        phases.mark("photos")
        exec_script(stack, "showcase-api", PHOTO_SCRIPT, 20, outputs).join()

        if reranker:
            phases.mark("reranker")
            exec_script(stack, "api", RERANK_SCRIPT, 20, outputs).join()

        phases.mark("burst")
        burst_visitors, burst_mcp = {}, {}
        threads = run_threads(
            [
                lambda i=i: visitor_story(
                    args.url, args.ca, burst_visitors, i, "FR-10502", sessions
                )
                for i in range(args.visitors)
            ]
            + [
                lambda i=i: mcp_story(args.url, args.ca, agent_key, intake, burst_mcp, i)
                for i in range(4)
            ]
        )
        threads.append(exec_script(stack, "showcase-api", PHOTO_SCRIPT, 45, outputs))
        if reranker:
            threads.append(exec_script(stack, "api", RERANK_SCRIPT, 45, outputs))
        for t in threads:
            t.join()

        phases.mark("cooldown")
        time.sleep(12)
        if reranker and args.unload_wait:
            # The service unloads the model after its idle period; show what that gives back.
            phases.mark("unloaded")
            time.sleep(args.unload_wait)
        phases.mark("end")
        # The kernel's own high-water mark per container (includes page cache, so an upper bound).
        peaks, oom = {}, {}
        for name in stack.names():
            value = sh(
                "docker", "exec", name, "cat", "/sys/fs/cgroup/memory.peak", check=False
            ).strip()
            if value.isdigit():
                peaks[name] = int(value)
            events = sh("docker", "exec", name, "cat", "/sys/fs/cgroup/memory.events", check=False)
            oom[name] = {
                k: int(v) for k, v in (row.split() for row in events.splitlines() if row.strip())
            }
    finally:
        sampler.stop_event.set()
        sampler.join(timeout=30)
        sh("docker", "rm", "-f", probe, check=False)
    summary = {
        "visitor_stories": visitors, "mcp_intake": mcp,
        "burst_visitor_stories": burst_visitors, "burst_mcp_intake": burst_mcp,
        "exec": outputs, "reranker_enabled": reranker, "cgroup_peaks": peaks, "memory_events": oom, "project": args.project,
    }  # fmt: skip
    (args.out / "run.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

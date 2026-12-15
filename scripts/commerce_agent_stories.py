"""M17-D: prove the agents work from another host, against a seeded local app.

Two stories run against a fresh isolated schema, the app, its workers, the webhook worker and the
keyed agent MCP server (all started by `scripts/commerce_delivery_local.py --agent-services`):

1. MCP client story. A scripted MCP client with a delegated key asks what needs attention,
   investigates FR-10501, receives a proposal with a one-time approval link, an approver approves
   it in a real browser (Playwright), the same approver then presses a separate "Confirm and create"
   button (its own request), and the case resolves.
2. Webhook story. A script plays a helpdesk: signed intake messages arrive, the case opens and is
   investigated (a manager switched webhook auto-investigation on), and `proposal.ready` and
   `case.needs_triage` arrive at a local webhook receiver that prints each event.

Requires a disposable COMMERCE_TEST_DATABASE_URL and locked dependencies. Fictional data. Without
`--live-bedrock` it uses the mock specialists (no paid calls). `--live-bedrock` runs the
specialists on Bedrock (needs COMMERCE_LIVE_BEDROCK=1; spend held by the database ledger).
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

MANAGER, PASSWORD = "operator", "fictional-agent-story-only"
INTEGRATION_SECRET = "fictional-story-integration-secret-32chars"
LINK_SECRET = "fictional-story-approval-link-secret-32chars"
FORBIDDEN = re.compile(r"approve|confirm|execute|escalate|send|create|refund|file|reject|decide")


class Api:
    """A tiny HTTP client for the app, signed in as the manager."""

    def __init__(self, base):
        self.base = base
        token = b64encode(f"{MANAGER}:{PASSWORD}".encode()).decode()
        self.auth = {"Authorization": "Basic " + token}

    def call(self, method, path, body=None, headers=None, expect=(200, 201, 202)):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={
                "Content-Type": "application/json",
                "Origin": self.base,
                **self.auth,
                **(headers or {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as problem:
            status, raw = problem.code, problem.read()
        if status not in expect:
            raise RuntimeError(f"{method} {path} answered {status}: {raw[:300]!r}")
        try:
            return json.loads(raw) if raw else {}
        except ValueError:  # an HTML page (the approval link)
            return {"html": raw.decode("utf-8", "replace")}


def step(name, **facts):
    print(json.dumps({"step": name, **facts}, default=str), flush=True)


def until(label, probe, timeout, pause=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        found = probe()
        if found:
            return found
        time.sleep(pause)
    raise RuntimeError(f"Timed out waiting for: {label}")


# --- story 1: an MCP client ----------------------------------------------------------


async def _mcp(url, secret, work):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx.AsyncClient(
        headers={"Authorization": "Bearer " + secret}, timeout=60
    ) as client:
        async with streamable_http_client(url, http_client=client) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await work(session)


def mcp_story(api, mcp_url, web_url, browser=True):
    started = time.time()
    key = api.call(
        "POST",
        "/api/agent-keys",
        {"label": "story assistant", "can_investigate": True, "daily_investigations": 20},
    )
    step("key issued by a manager", key_id=key["id"], scope="investigate")

    async def call(session, name, **arguments):
        result = await session.call_tool(name, arguments)
        if result.isError:
            raise RuntimeError(f"{name} failed: {result.content}")
        return result.structuredContent

    async def tools(session):
        return [tool.name for tool in (await session.list_tools()).tools]

    names = asyncio.run(_mcp(mcp_url, key["secret"], tools))
    bad = [name for name in names if FORBIDDEN.search(name)]
    if bad:
        raise SystemExit(f"The agent server offers tools that act: {bad}")
    step("tools offered", tools=names)

    attention = asyncio.run(
        _mcp(mcp_url, key["secret"], lambda s: call(s, "get_attention_summary"))
    )
    card = attention["cards"][0]
    orders = {row["order"] for row in card["cases"]}
    if "FR-10501" not in orders:
        raise SystemExit(f"FR-10501 is not in the attention summary: {sorted(orders)}")
    step("what needs my attention", total=card["total"], groups=card["groups"])

    started_work = asyncio.run(
        _mcp(mcp_url, key["secret"], lambda s: call(s, "investigate_case", order="FR-10501"))
    )
    step("investigate FR-10501", status=started_work.get("status") or started_work.get("cards"))

    def proposal():
        got = asyncio.run(
            _mcp(mcp_url, key["secret"], lambda s: call(s, "get_case", order="FR-10501"))
        )
        return next(
            (c for c in got["cards"] if c["type"] == "proposal" and c.get("approval_link")), None
        )

    proposal_card = until("a proposal with an approval link", proposal, 300)
    link = proposal_card["approval_link"]
    if "token" in link.split("?")[-1]:
        raise SystemExit("The approval link must not carry the token in a query string")
    step(
        "proposal ready",
        order=proposal_card["order"],
        action=proposal_card["action"],
        link_host=link.split("/api/")[0],
        seconds=round(time.time() - started),
    )

    if proposal_card["status"] != "awaiting_review" or proposal_card["approved_by"]:
        raise SystemExit("A proposal handed to an assistant must still be waiting for a person")

    if browser:
        subprocess.run(
            [
                "npx",
                "playwright",
                "test",
                "--config",
                "playwright.agent-story.config.ts",
            ],
            cwd=ROOT / "frontend",
            env=dict(
                os.environ,
                APPROVAL_LINK=link,
                COMMERCE_WEB_URL=web_url,
                COMMERCE_STAFF_USERNAME=MANAGER,
                COMMERCE_STAFF_PASSWORD=PASSWORD,
            ),
            check=True,
            timeout=180,
        )
    else:  # the same two requests the page makes, for machines without a browser
        token = link.rsplit("/", 1)[1]
        api.call("GET", "/api/approval-links/" + token)
        approved_link = api.call("POST", "/api/approval-links/approve", {"token": token})
        confirm_token = approved_link["confirm_token"]
    step("approved by an approver from the link")

    def approved():
        got = asyncio.run(
            _mcp(mcp_url, key["secret"], lambda s: call(s, "get_case", order="FR-10501"))
        )
        card = next(c for c in got["cards"] if c["type"] == "proposal")
        return card if card["operation_id"] and card["status"] == "approved" else None

    after = until("the approval to show", approved, 30)
    if after["created"]:
        raise SystemExit("Approving created something: creation must be a separate confirmation")
    if browser:  # the page's second button, "Confirm and create", was clicked in the browser
        pass
    else:  # the same second request the page makes, with the token the approval returned
        api.call("POST", "/api/approval-links/confirm", {"token": confirm_token})
    step("confirmed by a person (a separate action)")

    def resolved():
        got = asyncio.run(
            _mcp(mcp_url, key["secret"], lambda s: call(s, "get_case", order="FR-10501"))
        )
        card = next(c for c in got["cards"] if c["type"] == "proposal")
        return card if card["created"] else None

    done = until("the case to resolve", resolved, 120)
    step(
        "resolved", order=done["order"], status=done["status"], seconds=round(time.time() - started)
    )
    return {
        "seconds": round(time.time() - started),
        "tools": names,
        "operation": done["operation_id"],
    }


# --- story 2: a helpdesk and a webhook receiver --------------------------------------


class Receiver:
    """A local webhook receiver that verifies each signature and prints the event."""

    def __init__(self, port, secret_for):
        self.events, self.bad = [], []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                stamp = self.headers.get("X-DecisionOps-Timestamp", "")
                expected = (
                    "v1="
                    + hmac.new(
                        secret_for().encode(), f"{stamp}.".encode() + body, hashlib.sha256
                    ).hexdigest()
                )
                if not hmac.compare_digest(
                    expected, self.headers.get("X-DecisionOps-Signature", "")
                ):
                    outer.bad.append(self.headers.get("X-DecisionOps-Event"))
                    self.send_response(401)
                    self.end_headers()
                    return
                payload = json.loads(body)
                outer.events.append((self.headers["X-DecisionOps-Event"], payload))
                print(
                    json.dumps({"webhook": self.headers["X-DecisionOps-Event"], "data": payload}),
                    flush=True,
                )
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()

    def seen(self, event):
        return [data for name, data in self.events if name == event]


def webhook_story(api, receiver_port, receiver, base):
    started = time.time()
    settings = api.call(
        "PUT",
        "/api/integrations/settings",
        {"webhook_url": f"http://127.0.0.1:{receiver_port}/hook", "auto_investigate": True},
    )
    receiver_secret.append(settings["webhook_secret"])
    step("webhook configured by a manager", auto_investigate=settings["auto_investigate"])
    key = api.call("POST", "/api/integrations/keys", {"label": "story helpdesk"})

    def helpdesk(event_id, order, text):
        raw = json.dumps({"event_id": event_id, "order": order, "text": text}).encode()
        stamp = str(int(time.time()))
        signature = (
            "v1="
            + hmac.new(
                key["signing_secret"].encode(), f"{stamp}.".encode() + raw, hashlib.sha256
            ).hexdigest()
        )
        return _post_signed(base, key["id"], stamp, signature, raw)

    clear = helpdesk("story-1", "FR-10502", "My parcel never arrived. Please report it missing.")
    step(
        "helpdesk message: parcel never arrived",
        **{k: clear[k] for k in ("status", "investigation")},
    )
    if clear["investigation"] != "started":
        raise SystemExit("A clear report with auto-investigation on should start the investigation")
    triage = helpdesk(
        "story-2",
        "FR-10513",
        "Bonjour, mon colis est arrivé abîmé et j'en ai besoin avant vendredi pour un cadeau.",
    )
    step(
        "helpdesk message: damaged, with a deadline",
        status=triage["status"],
        claim=triage["claim_type"],
        deadline=triage["deadline"],
        investigation=triage["investigation"],
    )
    if triage["status"] != "needs_triage" or triage["investigation"] != "waiting_for_a_person":
        raise SystemExit("A claim must wait for a person")
    declined = helpdesk("story-3", "FR-10513", "What are your opening hours?")
    step("helpdesk message: unrelated", status=declined["status"], topic=declined["topic"])

    until("proposal.ready at the receiver", lambda: receiver.seen("proposal.ready"), 300, pause=1)
    until(
        "case.needs_triage at the receiver", lambda: receiver.seen("case.needs_triage"), 60, pause=1
    )
    ready = receiver.seen("proposal.ready")[0]["data"]
    if not ready.get("approval_link"):
        raise SystemExit("proposal.ready carries no approval link")
    if receiver.bad:
        raise SystemExit(f"Deliveries with a bad signature: {receiver.bad}")
    step("webhooks received", events=sorted({name for name, _ in receiver.events}))
    return {"seconds": round(time.time() - started), "events": len(receiver.events)}


receiver_secret = []


def _post_signed(base, key_id, stamp, signature, raw):
    request = urllib.request.Request(
        base + "/api/v1/intake/messages",
        data=raw,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-DecisionOps-Key": key_id,
            "X-DecisionOps-Timestamp": stamp,
            "X-DecisionOps-Signature": signature,
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


# --- orchestration -------------------------------------------------------------------


def main():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url

    from decisionops.agents.graph import graph_schema, setup_checkpoints
    from decisionops.store.database import database_engine
    from decisionops.store.portfolio_seed import seed

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8159)
    parser.add_argument("--mcp-port", type=int, default=8767)
    parser.add_argument("--receiver-port", type=int, default=8768)
    parser.add_argument("--no-browser", action="store_true", help="approve with two HTTP requests")
    parser.add_argument("--serve", action="store_true", help="seed and serve, run no story")
    parser.add_argument("--live-bedrock", action="store_true")
    args = parser.parse_args()
    if args.live_bedrock and os.environ.get("COMMERCE_LIVE_BEDROCK") != "1":
        parser.error("Live Bedrock costs money: set COMMERCE_LIVE_BEDROCK=1 to allow it")
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        parser.error("Set isolated COMMERCE_TEST_DATABASE_URL")
    schema = "agent_stories_" + uuid.uuid4().hex
    admin = database_engine(url)
    scoped = make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    engine = database_engine(scoped)
    with admin.begin() as c:
        c.exec_driver_sql("CREATE SCHEMA " + schema)
    child, receiver, started_at = None, None, time.time()
    web = f"http://127.0.0.1:{args.port}"
    try:
        config = Config(str(ROOT / "alembic.ini"))
        if args.live_bedrock:
            with admin.begin() as c:  # the spend ledger lives in the public schema
                config.attributes["connection"] = c
                command.upgrade(config, "head")
        with engine.begin() as c:
            config.attributes["connection"] = c
            command.upgrade(config, "head")
        seed(engine)
        setup_checkpoints(engine)
        env = dict(
            os.environ,
            COMMERCE_DATABASE_URL=scoped.render_as_string(hide_password=False),
            COMMERCE_STAFF_USERNAME=MANAGER,
            COMMERCE_STAFF_PASSWORD=PASSWORD,
            COMMERCE_HELPER_PASSWORD="fictional-helper-demo-only",
            COMMERCE_WEB_URL=web,
            COMMERCE_INTEGRATION_SECRET=INTEGRATION_SECRET,
            COMMERCE_APPROVAL_LINK_SECRET=LINK_SECRET,
            COMMERCE_WEBHOOK_LOCAL_RECEIVER=f"127.0.0.1:{args.receiver_port}",
            COMMERCE_WEBHOOK_POLL_SECONDS="1",
            LANGSMITH_TRACING="false",
            LANGCHAIN_TRACING_V2="false",
        )
        os.environ.update(
            COMMERCE_INTEGRATION_SECRET=INTEGRATION_SECRET,
            COMMERCE_APPROVAL_LINK_SECRET=LINK_SECRET,
        )
        (ROOT / "runs").mkdir(exist_ok=True)
        with open(ROOT / "runs/agent-stories-server.log", "w") as output:
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "scripts/commerce_delivery_local.py",
                    "--port",
                    str(args.port),
                    "--agent-services",
                    "--mcp-port",
                    str(args.mcp_port),
                    *(["--mode", "bedrock"] if args.live_bedrock else []),
                ],
                cwd=ROOT,
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
            for port, path in ((args.port, "/health"), (args.mcp_port, "/mcp")):
                for _ in range(300):
                    if child.poll() is not None:
                        raise RuntimeError("The app exited before readiness")
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=1):
                            break
                    except urllib.error.HTTPError:
                        break  # the MCP endpoint answers 401 or 405 without a key: it is up
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError(f"Port {port} readiness deadline")
            if args.serve:
                print(
                    json.dumps(
                        {"url": web + "/copilot", "mcp": f"http://127.0.0.1:{args.mcp_port}/mcp"}
                    ),
                    flush=True,
                )
                child.wait()
                return
            api = Api(web)
            receiver = Receiver(args.receiver_port, lambda: receiver_secret[-1])
            mcp_result = mcp_story(
                api, f"http://127.0.0.1:{args.mcp_port}/mcp", web, browser=not args.no_browser
            )
            hook_result = webhook_story(api, args.receiver_port, receiver, web)
            with engine.connect() as c:
                created, claims = c.exec_driver_sql(
                    "SELECT (SELECT count(*) FROM commerce_operations),"
                    " (SELECT count(*) FROM commerce_carrier_claims)"
                ).one()
                actors = [
                    row[0]
                    for row in c.exec_driver_sql(
                        "SELECT DISTINCT contracts->>'staff_actor' FROM commerce_adaptive_runs"
                        " WHERE contracts->>'staff_actor' IS NOT NULL ORDER BY 1"
                    )
                ]
            result = {
                "mcp_story": mcp_result,
                "webhook_story": hook_result,
                "operations": created,
                "claims": claims,
                "investigation_actors": actors,
            }
            if args.live_bedrock:
                from commerce_copilot_browser import live_check

                result.update(live_check(engine, started_at))
            print(json.dumps(result))
            if not any(a.startswith("mcp:") for a in actors) or not any(
                a.startswith("webhook:") for a in actors
            ):
                raise SystemExit(f"Expected mcp:* and webhook:* investigation actors: {actors}")
            if args.live_bedrock and (result["fallback_decisions"] or not result["model_answers"]):
                raise SystemExit("Live gate failed: decisions did not all come from Bedrock")
    finally:
        if receiver:
            receiver.close()
        if child:
            child.terminate()
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        engine.dispose()
        with admin.begin() as c:
            for name in (graph_schema(schema), schema):
                c.exec_driver_sql(
                    "DROP SCHEMA IF EXISTS "
                    + c.dialect.identifier_preparer.quote(name)
                    + " CASCADE"
                )
        admin.dispose()


if __name__ == "__main__":
    main()

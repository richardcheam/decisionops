"""Check Langfuse (EU) for trace hygiene in a time window, through the public v2 API.

Usage: LANGFUSE_PUBLIC_KEY=... LANGFUSE_SECRET_KEY=... LANGFUSE_BASE_URL=... \
    python scripts/verify_langfuse_traces.py <from ISO time> [<to ISO time>] [--expect-turns N]
Exit code 1 if a trace has no single named root, a root is a model call, a name is
"Unknown", a Copilot turn lacks a session id, or the Copilot turn count differs from N.
"""

import base64
from collections import Counter, defaultdict
import json
import os
import sys
import urllib.parse
import urllib.request

ROOTS = {
    "DecisionOps investigation",
    "Copilot turn",
    "Staff assistant turn",
    "Resolution options",
    "Message routing",
    "Case insight",
    "Photo reading",
}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    expect = None
    if "--expect-turns" in sys.argv:
        expect = int(sys.argv[sys.argv.index("--expect-turns") + 1])
        args = [a for a in args if a != str(expect)]
    start, end = args[0], (args[1] if len(args) > 1 else None)
    token = base64.b64encode(
        f"{os.environ['LANGFUSE_PUBLIC_KEY']}:{os.environ['LANGFUSE_SECRET_KEY']}".encode()
    ).decode()
    base = os.environ["LANGFUSE_BASE_URL"].rstrip("/")
    observations, cursor = [], None
    while True:
        query = {"limit": 1000, "fromStartTime": start, "fields": "core,basic"}
        if end:
            query["toStartTime"] = end
        if cursor:
            query["cursor"] = cursor
        request = urllib.request.Request(
            base + "/api/public/v2/observations?" + urllib.parse.urlencode(query),
            headers={"Authorization": "Basic " + token},
        )
        page = json.load(urllib.request.urlopen(request, timeout=30))
        observations += page["data"]
        cursor = page["meta"].get("cursor")
        if not cursor or not page["data"]:
            break
    traces = defaultdict(list)
    for item in observations:
        traces[item["traceId"]].append(item)
    roots = [[o for o in items if o.get("isRootObservation")] for items in traces.values()]
    names = Counter(r["name"] for group in roots for r in group)
    turns = [r for group in roots for r in group if r["name"] == "Copilot turn"]
    problems = {
        "traces without exactly one root": sum(len(g) != 1 for g in roots),
        "root names outside the allowlist": sum(n for k, n in names.items() if k not in ROOTS),
        "root names starting 'model:'": sum(n for k, n in names.items() if k.startswith("model:")),
        "generations that are roots": sum(
            1 for o in observations if o["type"] == "GENERATION" and o.get("isRootObservation")
        ),
        "names empty or containing Unknown": sum(
            1 for o in observations if not o["name"] or "unknown" in o["name"].lower()
        ),
        "Copilot turns without a session id": sum(1 for t in turns if not t.get("sessionId")),
    }
    if expect is not None:
        problems["Copilot turns missing against the expected count"] = abs(expect - len(turns))
    generations = Counter(o["name"] for o in observations if o["type"] == "GENERATION")
    print(
        json.dumps(
            {
                "window": [start, end],
                "traces": len(traces),
                "observations": len(observations),
                "root_names": dict(names),
                "copilot_turns": len(turns),
                "sessions": len({t["sessionId"] for t in turns if t.get("sessionId")}),
                "generation_names": dict(generations),
                "problems": problems,
            },
            indent=2,
        )
    )
    sys.exit(1 if any(problems.values()) else 0)


if __name__ == "__main__":
    main()

"""Generate the architecture diagram from DecisionOps' LangGraph definition."""

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    from decisionops.agents.graph import build_graph

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the saved diagram is stale")
    args = parser.parse_args()
    path = ROOT / "docs" / "architecture.md"
    start, end = "<!-- workflow-diagram:start -->", "<!-- workflow-diagram:end -->"
    source = path.read_text(encoding="utf-8")
    diagram = build_graph().get_graph().draw_mermaid().strip()
    updated, count = re.subn(
        re.escape(start) + r".*?" + re.escape(end),
        lambda _: f"{start}\n\n```mermaid\n{diagram}\n```\n\n{end}",
        source,
        flags=re.DOTALL,
    )
    if count != 1:
        parser.error("Expected one workflow diagram marker pair")
    if args.check:
        return int(updated != source)
    path.write_text(updated, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""List first-party modules with no path from a runtime, test or operator entry point."""

import ast
import importlib.util
import re
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_NAME = re.compile(r"\bdecisionops(?:\.[a-z][a-z0-9_]*)+")


def dependencies(path, package, modules):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    candidates = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            candidates.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            source = node.module or ""
            if node.level:
                if not package:
                    continue
                source = importlib.util.resolve_name("." * node.level + source, package)
            candidates.add(source)
            candidates.update(f"{source}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # Dynamic import and subprocess module names written as string literals.
            candidates.update(MODULE_NAME.findall(node.value))
    return modules.intersection(
        ".".join(name.split(".")[:i])
        for name in candidates
        for i in range(1, len(name.split(".")) + 1)
    )


def main():
    files = {
        ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__"): path
        for path in (ROOT / "decisionops").rglob("*.py")
    }
    modules = set(files)
    edges = {
        name: dependencies(
            path, name if path.name == "__init__.py" else name.rpartition(".")[0], modules
        )
        for name, path in files.items()
    }
    manifests = [
        ROOT / "compose.yaml",
        *(ROOT / "deploy/local").glob("Dockerfile*"),
        *(ROOT / "deploy/production").glob("*.sh"),
        ROOT / "deploy/production/compose.prod.yaml",
    ]
    runtime = set().union(*(set(MODULE_NAME.findall(path.read_text())) for path in manifests))
    entry_points = set(runtime)
    # Owner-run command in docs/operations.md builds the optional shared policy index.
    entry_points.add("decisionops.store.public_policy")
    for folder in ("scripts", "tests", "migrations", "evals"):
        for path in (ROOT / folder).rglob("*.py"):
            entry_points.update(dependencies(path, "", modules))
    reached = set()
    pending = deque(entry_points.intersection(modules))
    while pending:
        name = pending.popleft()
        if name not in reached:
            reached.add(name)
            pending.extend(edges[name])
    # Importing any child initializes its package even without an explicit AST edge.
    reached.update(
        module for module in modules if any(name.startswith(module + ".") for name in reached)
    )
    orphaned = sorted(modules - reached)
    print(f"{len(modules)} modules; {len(reached)} reachable from declared entry points")
    for module in orphaned:
        print(f"orphan: {module}")
    return int(bool(orphaned))


if __name__ == "__main__":
    raise SystemExit(main())

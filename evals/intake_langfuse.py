"""Upload the frozen fictional intake splits to a loopback Langfuse project."""

import argparse
from hashlib import sha256
import json
import os
from urllib.parse import urlsplit

from intake_cases import ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("v1", "v2", "v3"), default="v1")
    args = parser.parse_args()

    from langfuse import Langfuse

    base_url = os.environ.get("LANGFUSE_BASE_URL", "http://127.0.0.1:8134")
    url = urlsplit(base_url)
    if (
        url.scheme != "http"
        or url.hostname != "127.0.0.1"
        or url.username
        or url.password
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise ValueError("Dataset upload is limited to loopback Langfuse")
    client = Langfuse(
        base_url=base_url,
        public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
        secret_key=os.environ["LANGFUSE_SECRET_KEY"],
        tracing_enabled=False,
        timeout=10,
    )
    splits = (
        ((ROOT.with_name("intake-" + args.dataset), "heldout"),)
        if args.dataset != "v1"
        else (
            (ROOT, "dev"),
            (ROOT, "heldout"),
        )
    )
    for root, split in splits:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        file = f"{split}.jsonl"
        payload = (root / file).read_bytes()
        rows = [json.loads(line) for line in payload.splitlines()]
        expected = manifest[file]
        if len(rows) != expected["count"] or sha256(payload).hexdigest() != expected["sha256"]:
            raise ValueError("Frozen intake data does not match the manifest")
        name = f"decisionops-intake-{args.dataset}-{split}"
        client.create_dataset(name=name, metadata=expected)
        for row in rows:
            client.create_dataset_item(
                dataset_name=name,
                id=row["id"],
                input={"message": row["message"]},
                expected_output=row["gold"],
                metadata={"family": row["family"]},
            )
        print(f"{name}: uploaded {len(rows)} fictional examples")


if __name__ == "__main__":
    main()

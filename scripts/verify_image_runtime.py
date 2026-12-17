"""Build the app image fresh and check it can read everything the app needs at runtime.

The browser and live gates run the app from the working tree, where config/ always exists, so they
cannot see a file that deploy/local/Dockerfile.app forgot to copy. This builds the image from the current
checkout (never a cached tag) and runs the same validation the app runs at startup inside it.
Usage: python scripts/verify_image_runtime.py [--keep]
"""

import subprocess
import sys

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
CHECK = (
    "from decisionops import runtime_config as r; from decisionops.platforms.client import settings; "
    "from decisionops.domain import evidence_images; "  # needs Pillow in the image
    "import decisionops.mcp.agent, decisionops.agents.webhook_worker; "  # needs the mcp package
    "r.validate(); settings(); evidence_images.sanitize(__import__('base64').b64decode("
    "'/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgICAgMCAgIDAwMDBAYEBAQEBAgGBgUGCQgKCgkICQkKDA8MCgsOCwkJDRENDg8QEBEQCgwSExIQEw8QEBD/yQALCAABAAEBAREA/8wABgAQEAX/2gAIAQEAAD8A0s8g/9k='"
    ")); print('runtime config ok:', ', '.join(r.RUNTIME_CONFIG))"
)


def main():
    sha = (
        subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip()
        or "local"
    )
    tag = f"decisionops-app:image-check-{sha}"
    subprocess.run(
        ["docker", "build", "-q", "-f", "deploy/local/Dockerfile.app", "-t", tag, "."],
        cwd=ROOT,
        check=True,
    )
    try:
        done = subprocess.run(
            ["docker", "run", "--rm", "--entrypoint", "python", tag, "-B", "-c", CHECK],
            capture_output=True,
            text=True,
        )
        print(done.stdout.strip() or done.stderr.strip()[-600:])
        if done.returncode:
            sys.exit("Image check failed: the built image cannot read its runtime config")
    finally:
        if "--keep" not in sys.argv:
            subprocess.run(["docker", "rmi", "-f", tag], capture_output=True)


if __name__ == "__main__":
    main()

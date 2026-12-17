"""Check that the models a deployment profile names are served by its provider's endpoint.

Mistral: "Regional endpoints only serve models hosted in that region", so list the models on the EU base URL before
sending production traffic (https://docs.mistral.ai/inference/regional-inference). Listing is free and sends no
prompt. Needs the profile's key in the environment (MISTRAL_API_KEY), which is never printed.

    DECISIONOPS_PROFILE=eu-cloud .venv/bin/python -B scripts/check_provider_models.py

Exit code 0 when every role's model is served, 1 when one is missing or the provider cannot be reached.
"""

import os
from pathlib import Path
import sys

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from decisionops.llm import profiles  # noqa: E402


def served_models(profile, transport=None):
    key = os.environ.get(profile.api_key_env or "")
    if not key:
        raise ValueError(f"Set {profile.api_key_env} to list the provider's models")
    with httpx.Client(
        base_url=profile.endpoint,
        headers={"Authorization": f"Bearer {key}"},
        timeout=15,
        follow_redirects=False,
        trust_env=False,
        transport=transport,
    ) as client:
        reply = client.get("/models")
    reply.raise_for_status()
    return {item["id"] for item in reply.json().get("data", [])}


def check(profile, transport=None):
    """Return {role: (model, served)}. Aliases such as "-latest" count as served when listed."""
    served = served_models(profile, transport)
    return {role: (model, model in served) for role, model in profile.selection.items()}


def main():
    profile = profiles.load(os.environ.get("DECISIONOPS_PROFILE", "eu-cloud"))
    if profile.provider == "bedrock":
        print(f"{profile.name}: models are listed in the AWS console, nothing to check here.")
        return 0
    if profile.name == "local":
        print(
            "local: ask your server (`ollama list`, or GET /v1/models on vLLM); it needs no key here."
        )
        return 0
    try:
        result = check(profile)
    except (ValueError, httpx.HTTPError) as error:
        print(f"{profile.name}: could not list models: {type(error).__name__}")
        return 1
    print(f"{profile.name} at {profile.endpoint}")
    for role, (model, ok) in result.items():
        print(f"  {role:14} {model:24} {'served' if ok else 'NOT SERVED by this endpoint'}")
    return 0 if all(ok for _, ok in result.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

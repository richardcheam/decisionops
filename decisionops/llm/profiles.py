"""Deployment profiles: one setting, DECISIONOPS_PROFILE, picks the model provider for every model-using component.

``aws`` (the default) runs the roles in config/model_costs.toml [selection] on Bedrock. ``eu-cloud`` runs them on an
EU provider's OpenAI-compatible endpoint (Mistral's EU endpoint as shipped; OVHcloud AI Endpoints by editing the
profile). ``local`` runs them on your own vLLM or Ollama server. All three go through a metered adapter with the
same ledger, per-role allowlist, output bound, timeouts and retries, so a profile changes who answers and never
what a model may do.
"""

from dataclasses import dataclass
import os
from urllib.parse import urlsplit

from decisionops.llm.public_bedrock import catalog

ROLES = ("default_small", "large", "vision", "vision_fallback")
VISION_ROLES = ("vision", "vision_fallback")
DEFAULT = "aws"
# The only hosts a profile may call over https. The global api.mistral.ai makes no commitment about where inference
# runs, so it is not here. OVHcloud's host is listed so a profile can name it; no OVHcloud model or price ships.
HTTPS_HOSTS = {"api.eu.mistral.ai", "oai.endpoints.kepler.ai.cloud.ovh.net"}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "ollama-host"}


@dataclass(frozen=True)
class Profile:
    name: str
    provider: str  # bedrock or openai_compatible
    endpoint: str | None
    api_key_env: str | None
    data_location: str
    selection: dict
    dense_policy_lookup: bool
    priced: bool  # False for a local server: no price table, calls are free but still counted and bounded


def profile_names():
    return sorted(catalog().get("profiles", {}))


def _local_selection(config):
    """A local server serves whatever the owner installed, so its model names come from the environment."""
    text = os.environ.get(config["model_env"]) or config["default_model"]
    vision = os.environ.get(config["vision_env"], "")
    selection = {"default_small": text, "large": text}
    if vision:
        selection.update(vision=vision, vision_fallback=vision)
    return selection


def _check_endpoint(name, provider, endpoint):
    url = urlsplit(endpoint or "")
    clean = url.username is None and url.password is None and not url.query and not url.fragment
    if provider == "openai_compatible" and name == "local":
        ok = url.scheme in ("http", "https") and url.hostname in LOCAL_HOSTS
    else:
        ok = url.scheme == "https" and url.hostname in HTTPS_HOSTS
    if not (ok and clean and url.path.rstrip("/").endswith("/v1")):
        raise ValueError(
            f"Profile {name} must use an approved HTTPS endpoint (or a local server for local)"
        )


def load(name):
    table = catalog().get("profiles", {})
    if name not in table:
        raise ValueError(f"Set DECISIONOPS_PROFILE to one of: {', '.join(profile_names())}")
    config = table[name]
    provider = config["provider"]
    priced = config.get("priced", True)
    if provider == "bedrock":
        selection = catalog()["selection"]
    elif "model_env" in config:
        selection = _local_selection(config)
    else:
        selection = config.get("selection", {})
    selection = {role: selection[role] for role in ROLES if role in selection}
    required = ROLES if priced else ("default_small", "large")
    if not set(required) <= set(selection) or set(selection) - set(ROLES):
        raise ValueError(f"Profile {name} must name a model for each role: {', '.join(required)}")
    unpriced = (
        sorted({m for m in selection.values() if m not in catalog()["models"]}) if priced else []
    )
    if unpriced:
        raise ValueError(f"Profile {name} uses models with no price: {', '.join(unpriced)}")
    endpoint = config.get("endpoint")
    if provider != "bedrock":
        endpoint = (
            os.environ.get(config["endpoint_env"], endpoint)
            if "endpoint_env" in config
            else endpoint
        )
        _check_endpoint(name, provider, endpoint)
    return Profile(
        name=name,
        provider=provider,
        endpoint=endpoint,
        api_key_env=config.get("api_key_env"),
        data_location=config["data_location"],
        selection=selection,
        dense_policy_lookup=bool(config.get("dense_policy_lookup", False)),
        priced=priced,
    )


def active():
    return load(os.environ.get("DECISIONOPS_PROFILE", DEFAULT))


def validate(*, require_key=True):
    """Fail at startup, not on the first request: unknown profile, unpriced model, unapproved host, missing key."""
    profile = active()
    if require_key and profile.api_key_env and not os.environ.get(profile.api_key_env):
        raise ValueError(f"Set {profile.api_key_env} to use the {profile.name} profile")
    return profile


def has_role(role):
    return role in active().selection


def role_model(role="default_small", *, gateway=None):
    """The model for one role under the active profile. ``gateway`` is a test double for the provider call."""
    profile = active()
    if role not in profile.selection:
        raise ValueError(f"The {profile.name} profile has no model for {role}")
    if profile.provider == "bedrock":
        from decisionops.llm.public_bedrock import PublicBedrockModel

        return PublicBedrockModel(role, gateway=gateway)
    from decisionops.llm.public_compat import PublicCompatModel

    return PublicCompatModel(role, profile=profile, transport=gateway)


def summary():
    """What the status page may say: the profile, its provider, where it runs and the model for each role."""
    profile = active()
    return {
        "name": profile.name,
        "provider": profile.provider,
        "data_location": profile.data_location,
        "roles": dict(profile.selection),
    }

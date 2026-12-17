"""Deployment profiles: one setting, DECISIONOPS_PROFILE, picks the model provider for every model-using component.

``aws`` (the default) runs the roles in config/model_costs.toml [selection] on Bedrock. ``eu-sovereign`` runs them on
Mistral's EU regional endpoint. Both go through a metered adapter with the same ledger, price table, per-role allowlist
and output bound, so a profile changes who answers and never what a model may do.
"""

from dataclasses import dataclass
import os
from urllib.parse import urlsplit

from decisionops.llm.public_bedrock import catalog

ROLES = ("default_small", "large", "vision", "vision_fallback")
DEFAULT = "aws"
# The only hosts a profile may call. The global api.mistral.ai makes no commitment about where inference runs.
ALLOWED_HOSTS = {"mistral": {"api.eu.mistral.ai"}}


@dataclass(frozen=True)
class Profile:
    name: str
    provider: str
    endpoint: str | None
    api_key_env: str | None
    data_location: str
    selection: dict
    dense_policy_lookup: bool


def profile_names():
    return sorted(catalog().get("profiles", {}))


def load(name):
    table = catalog().get("profiles", {})
    if name not in table:
        raise ValueError(f"Set DECISIONOPS_PROFILE to one of: {', '.join(profile_names())}")
    config = table[name]
    provider = config["provider"]
    selection = catalog()["selection"] if provider == "bedrock" else config.get("selection", {})
    selection = {role: selection[role] for role in ROLES if role in selection}
    if set(selection) != set(ROLES):
        raise ValueError(f"Profile {name} must name a model for each role: {', '.join(ROLES)}")
    unpriced = sorted({model for model in selection.values() if model not in catalog()["models"]})
    if unpriced:
        raise ValueError(f"Profile {name} uses models with no price: {', '.join(unpriced)}")
    endpoint = config.get("endpoint")
    if provider != "bedrock":
        url = urlsplit(endpoint or "")
        if (
            provider not in ALLOWED_HOSTS
            or url.scheme != "https"
            or url.hostname not in ALLOWED_HOSTS[provider]
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
        ):
            raise ValueError(f"Profile {name} must use an approved HTTPS endpoint")
    return Profile(
        name=name,
        provider=provider,
        endpoint=endpoint,
        api_key_env=config.get("api_key_env"),
        data_location=config["data_location"],
        selection=selection,
        dense_policy_lookup=bool(config.get("dense_policy_lookup", False)),
    )


def active():
    return load(os.environ.get("DECISIONOPS_PROFILE", DEFAULT))


def validate(*, require_key=True):
    """Fail at startup, not on the first request: unknown profile, unpriced model, unapproved host, missing key."""
    profile = active()
    if require_key and profile.api_key_env and not os.environ.get(profile.api_key_env):
        raise ValueError(f"Set {profile.api_key_env} to use the {profile.name} profile")
    return profile


def role_model(role="default_small", *, gateway=None):
    """The model for one role under the active profile. ``gateway`` is a test double for the provider call."""
    profile = active()
    if profile.provider == "bedrock":
        from decisionops.llm.public_bedrock import PublicBedrockModel

        return PublicBedrockModel(role, gateway=gateway)
    from decisionops.llm.public_mistral import PublicMistralModel

    return PublicMistralModel(role, profile=profile, transport=gateway)


def summary():
    """What the status page may say: the profile, its provider, where it runs and the model for each role."""
    profile = active()
    return {
        "name": profile.name,
        "provider": profile.provider,
        "data_location": profile.data_location,
        "roles": dict(profile.selection),
    }

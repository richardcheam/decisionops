"""Files the running app reads from config/, checked when it starts and when it reports ready.

Every file listed here must also be copied into the image by deploy/local/Dockerfile.app;
tests/test_runtime_config.py keeps the list, the source and the Dockerfile in step.
"""

from pathlib import Path
import tomllib

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"
RUNTIME_CONFIG = ("model_costs.toml", "platforms.toml")
TRANSPORTS = {"in-process", "mcp"}


class RuntimeConfigError(RuntimeError):
    pass


def validate(directory=None):
    """Read and sanity-check every runtime config file; raise one clear error otherwise."""
    root = Path(directory) if directory is not None else CONFIG_DIR
    loaded = {}
    for name in RUNTIME_CONFIG:
        path = root / name
        try:
            with path.open("rb") as handle:
                loaded[name] = tomllib.load(handle)
        except FileNotFoundError:
            raise RuntimeConfigError(f"Missing runtime config file: {path}") from None
        except (tomllib.TOMLDecodeError, OSError) as error:
            raise RuntimeConfigError(f"Unreadable runtime config file {path}: {error}") from None
    if "models" not in loaded["model_costs.toml"]:
        raise RuntimeConfigError("model_costs.toml has no [models] table")
    for platform in ("shop", "carrier"):
        entry = loaded["platforms.toml"].get(platform)
        if not isinstance(entry, dict) or entry.get("transport") not in TRANSPORTS:
            raise RuntimeConfigError(f"platforms.toml [{platform}] needs a valid transport")
        if entry["transport"] == "mcp" and not entry.get("url"):
            raise RuntimeConfigError(f"platforms.toml [{platform}] needs a url for mcp")
    return loaded

"""Every file the app reads from config/ is validated at startup and shipped in the image."""

from pathlib import Path
import re

import pytest

from decisionops import runtime_config
from tests.test_copilot import copilot_app  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]


def test_every_config_file_the_source_reads_is_in_the_runtime_list():
    found = set()
    for path in (ROOT / "decisionops").rglob("*.py"):
        found |= set(re.findall(r"config/([A-Za-z0-9_.-]+\.toml)", path.read_text()))
    assert found, "the scan should find the files the app reads"
    assert found <= set(runtime_config.RUNTIME_CONFIG), found - set(runtime_config.RUNTIME_CONFIG)


def test_the_image_copies_every_runtime_config_file():
    dockerfile = (ROOT / "deploy/local/Dockerfile.app").read_text()
    copied = set(re.findall(r"^COPY\s+config/(\S+)\s+\./config/\1\s*$", dockerfile, re.M))
    for name in runtime_config.RUNTIME_CONFIG:
        assert (ROOT / "config" / name).is_file()
        assert name in copied, f"deploy/local/Dockerfile.app does not copy config/{name}"


def test_missing_or_broken_config_is_one_clear_error(tmp_path):
    for name in runtime_config.RUNTIME_CONFIG:
        (tmp_path / name).write_text((ROOT / "config" / name).read_text())
    assert runtime_config.validate(tmp_path)
    (tmp_path / "platforms.toml").unlink()
    with pytest.raises(runtime_config.RuntimeConfigError, match="platforms.toml"):
        runtime_config.validate(tmp_path)
    (tmp_path / "platforms.toml").write_text('[shop]\ntransport = "carrier-pigeon"\n')
    with pytest.raises(runtime_config.RuntimeConfigError, match="transport"):
        runtime_config.validate(tmp_path)


def test_the_app_refuses_to_start_without_its_config(copilot_app, monkeypatch, tmp_path):  # noqa: F811
    engine, _ = copilot_app
    from decisionops.api.app import create_app

    monkeypatch.setattr(runtime_config, "CONFIG_DIR", tmp_path)
    with pytest.raises(runtime_config.RuntimeConfigError, match="Missing runtime config"):
        create_app(
            engine, username="operator", password="fictional-long-password", store_id="demo-store"
        )


def test_readiness_fails_when_a_config_file_disappears(copilot_app, monkeypatch, tmp_path):  # noqa: F811
    _, api = copilot_app
    assert api.get("/ready").status_code == 200
    monkeypatch.setattr(runtime_config, "CONFIG_DIR", tmp_path)
    response = api.get("/ready")
    assert response.status_code == 503
    assert "configuration" in response.text

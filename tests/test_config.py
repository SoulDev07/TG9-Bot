"""Tests for configuration loading, source precedence, and validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.config import BotConfig


def test_config_loads_from_json_and_env_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.json").write_text(
        json.dumps({"prefix": "?", "owners": [111], "data_retention_days": 14}),
        encoding="utf-8",
    )
    monkeypatch.setenv("TOKEN", "secret-token")
    monkeypatch.setenv("PREFIX", "!")

    config = BotConfig()
    assert config.token.get_secret_value() == "secret-token"
    assert config.prefix == "!"
    assert config.is_owner(111) is True
    assert config.is_owner(222) is False
    assert config.data_retention_days == 14


def test_config_rejects_non_positive_retention_days() -> None:
    with pytest.raises(ValidationError):
        BotConfig(data_retention_days=0)

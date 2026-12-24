from pathlib import Path

import pytest
from pydantic import ValidationError

from marlowe.config import Settings


def test_defaults_are_valid() -> None:
    settings = Settings(_env_file=None)
    assert settings.scan_interval_seconds == 300
    assert settings.database_path == Path("data") / "marlowe.duckdb"


def test_environment_overrides_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MARLOWE_SCAN_INTERVAL_SECONDS", "60")
    monkeypatch.setenv("MARLOWE_POLYMARKET_TAG_IDS", "[1]")
    settings = Settings(_env_file=None)
    assert settings.scan_interval_seconds == 60
    assert settings.polymarket_tag_ids == [1]


def test_rejects_non_positive_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MARLOWE_SCAN_INTERVAL_SECONDS", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)

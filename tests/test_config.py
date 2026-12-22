from decimal import Decimal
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


def test_llm_budget_and_key_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MARLOWE_LLM_BUDGET_DOLLARS", "2.50")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    settings = Settings(_env_file=None)
    assert settings.llm_budget_dollars == Decimal("2.50")
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-test"
    assert "sk-test" not in repr(settings)  # the key never shows up in logs or tracebacks

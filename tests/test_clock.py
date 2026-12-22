from datetime import UTC, datetime, timedelta, timezone

import pytest

from marlowe.clock import parse_utc, to_storage, utc_now


def test_parse_utc_accepts_z_suffix_and_offsets() -> None:
    assert parse_utc("2026-12-25T03:30:00Z") == datetime(2026, 12, 25, 3, 30, tzinfo=UTC)
    assert parse_utc("2026-12-24T22:30:00-05:00") == datetime(2026, 12, 25, 3, 30, tzinfo=UTC)


def test_parse_utc_rejects_naive_timestamps() -> None:
    with pytest.raises(ValueError, match="offset"):
        parse_utc("2026-12-25T03:30:00")


def test_to_storage_drops_zone_after_converting_to_utc() -> None:
    eastern = datetime(2026, 12, 24, 22, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert to_storage(eastern) == datetime(2026, 12, 25, 3, 30, tzinfo=UTC).replace(tzinfo=None)


def test_to_storage_rejects_naive() -> None:
    with pytest.raises(ValueError, match="naive"):
        to_storage(datetime(2026, 1, 1))  # noqa: DTZ001 - deliberately naive


def test_utc_now_is_aware() -> None:
    assert utc_now().tzinfo is UTC

"""UTC time helpers. Marlowe never handles local time; every datetime it keeps is UTC."""

from datetime import UTC, datetime


def utc_now() -> datetime:
    """The current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


def parse_utc(text: str) -> datetime:
    """Parse an ISO-8601 timestamp such as ``2026-12-25T03:30:00Z`` into aware UTC.

    A timestamp without an offset is rejected rather than guessed at.
    """
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp has no UTC offset: {text!r}")
    return parsed.astimezone(UTC)


def from_storage(ts: datetime) -> datetime:
    """Turn a naive-UTC datetime read from storage back into an aware UTC datetime."""
    return ts.replace(tzinfo=UTC)


def to_storage(ts: datetime) -> datetime:
    """Convert an aware datetime to the naive-UTC form stored in DuckDB and Parquet."""
    if ts.tzinfo is None:
        raise ValueError("refusing to store a naive datetime; its zone is unknown")
    return ts.astimezone(UTC).replace(tzinfo=None)

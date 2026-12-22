"""Builders for test records: each test states only the fields it cares about."""

from datetime import UTC, datetime
from fractions import Fraction
from typing import Any

from marlowe.market_data import Market, Strike, StrikeType, Venue

ADVANCE_RULES = "If {team} reaches the 2027 final, then the market resolves to Yes."


def make_market(**overrides: Any) -> Market:
    fields: dict[str, Any] = {
        "id": "kalshi:M",
        "venue": Venue.KALSHI,
        "event_id": "EVENT",
        "event_title": "Event",
        "question": "Event: Yes",
        "rules_text": "If it happens, then the market resolves to Yes.",
        "category": "Sports",
        "close_ts": datetime(2027, 6, 30, tzinfo=UTC),
        "status": "active",
        "result": None,
        "fee_rate": Fraction(1),
        "outcome_label": "Yes",
        "exclusive_event": False,
        "strike": None,
        "underlying": "",
    }
    fields.update(overrides)
    return Market(**fields)


def make_rung(yards: int, strike_type: StrikeType = StrikeType.GREATER) -> Market:
    """A rung of a Mahomes-style passing-yards ladder, with rules written from one template."""
    label = f"{yards:,}+ passing yards"
    return make_market(
        id=f"kalshi:YDS-{yards}",
        event_id="YDS",
        question=f"Career passing yards: {label}",
        rules_text=f"If the player records at least {yards:,} career passing yards, "
        "then the market resolves to Yes.",
        outcome_label=label,
        strike=Strike(strike_type, yards - 0.5, None),
        underlying='{"football_player": "mahomes"}',
    )

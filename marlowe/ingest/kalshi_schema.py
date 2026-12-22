"""Pydantic models for the parts of Kalshi's public REST responses that Marlowe reads.

Reference: https://docs.kalshi.com/api-reference (checked 2026-12-21). Prices arrive as dollar
strings ("0.5600") and sizes as fixed-point strings ("13.00"); both are kept as text here and
parsed exactly in ``kalshi.py``.
"""

from pydantic import BaseModel


class KalshiSeries(BaseModel):
    """A series groups recurring events. Category and fee terms live here, not on markets."""

    ticker: str
    title: str
    category: str
    fee_type: str
    fee_multiplier: float | str


class KalshiSeriesList(BaseModel):
    series: list[KalshiSeries] | None = None


class KalshiMarket(BaseModel):
    """One market from ``GET /events?with_nested_markets=true``, top of book included.

    The ``*_dollars`` and ``*_size_fp`` fields are the best bid and ask with their resting
    size. The list responses are briefly cached by Kalshi, so they can trail the live book by
    a few seconds.
    """

    ticker: str
    event_ticker: str
    market_type: str
    yes_sub_title: str
    status: str
    result: str
    close_time: str
    rules_primary: str
    rules_secondary: str
    yes_bid_dollars: str
    yes_bid_size_fp: str
    yes_ask_dollars: str
    yes_ask_size_fp: str
    volume_fp: str
    strike_type: str | None = None
    floor_strike: float | None = None
    cap_strike: float | None = None
    custom_strike: dict[str, str] | None = None  # e.g. {"football_player": "<id>"}


class KalshiEvent(BaseModel):
    event_ticker: str
    series_ticker: str
    title: str
    mutually_exclusive: bool
    markets: list[KalshiMarket] = []


class KalshiEventsPage(BaseModel):
    events: list[KalshiEvent]
    cursor: str

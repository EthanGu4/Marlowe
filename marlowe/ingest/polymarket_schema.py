"""Pydantic models for the parts of Polymarket's public APIs that Marlowe reads.

Gamma (market metadata): https://docs.polymarket.com/market-data/market-details.md
CLOB (order books):      https://docs.polymarket.com/market-data/prices-order-books.md
Both checked 2026-12-21. ``outcomes`` and ``clobTokenIds`` arrive as JSON-encoded strings.
"""

import json

from pydantic import BaseModel, Field, field_validator


class GammaTag(BaseModel):
    id: str
    label: str


class GammaEvent(BaseModel):
    id: str
    title: str


class GammaFeeSchedule(BaseModel):
    rate: float
    exponent: int


class GammaMarket(BaseModel):
    id: str
    condition_id: str = Field(alias="conditionId")
    question: str
    description: str
    end_date: str = Field(alias="endDate")
    outcomes: list[str]
    clob_token_ids: list[str] | None = Field(alias="clobTokenIds", default=None)  # None on v2
    enable_order_book: bool = Field(alias="enableOrderBook")
    accepting_orders: bool = Field(alias="acceptingOrders")
    closed: bool
    fees_enabled: bool = Field(alias="feesEnabled")
    fee_schedule: GammaFeeSchedule | None = Field(alias="feeSchedule", default=None)
    events: list[GammaEvent] = []
    group_item_title: str | None = Field(alias="groupItemTitle", default=None)
    neg_risk: bool = Field(alias="negRisk", default=False)

    @field_validator("outcomes", "clob_token_ids", mode="before")
    @classmethod
    def _decode_json_list(cls, value: object) -> object:
        """Gamma sends these lists as JSON text, e.g. ``"[\\"Yes\\", \\"No\\"]"``."""
        return json.loads(value) if isinstance(value, str) else value


class GammaMarketsPage(BaseModel):
    """A page of markets, left unparsed so one malformed market cannot sink the page."""

    markets: list[dict[str, object]]
    next_cursor: str | None = None


class BookLevel(BaseModel):
    price: str
    size: str


class OrderBook(BaseModel):
    """One token's book. ``timestamp`` is milliseconds since the Unix epoch, as text."""

    asset_id: str
    timestamp: str
    bids: list[BookLevel]
    asks: list[BookLevel]

"""The paper desk's trades: what entering, settling and earning on a bundle mean.

A flagged violation is only a claim that a bundle *was* cheap in one scan. The desk asks the
honest follow-up: had you seen it and traded, what would you have paid? It enters one scan
after detection, at that scan's asks (no lookahead), only if the bundle still clears the
buffer at real size; otherwise the trade is recorded as gone. It holds every leg to resolution
and checks the payout against the guarantee: a bundle that pays less proves a link was wrong.

Return is measured per day of locked capital, because these markets can tie money up for
years, and a 2c edge locked for two years earns less than cash.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from marlowe.checks.pairs import Leg, Outcome
from marlowe.market_data import Market
from marlowe.money import Micros, MicroShares
from marlowe.store.violations import CheckedBundle, Ledger

SECONDS_PER_DAY = 86_400
DAYS_PER_YEAR = 365


class TradeStatus(StrEnum):
    OPEN = "open"  # entered, waiting for every leg's market to resolve
    GONE = "gone"  # no longer worth entering one scan after detection
    SETTLED = "settled"  # every leg resolved; paid at least the guarantee
    BROKEN = "broken"  # paid less than guaranteed: the link or group was wrong


@dataclass(frozen=True)
class Detection:
    """A violation episode that first cleared the buffer at real size in one scan."""

    subject: Ledger
    subject_id: str
    detected_ts: datetime

    @property
    def trade_id(self) -> str:
        return f"{self.subject_id}@{self.detected_ts:%Y%m%dT%H%M%S}"


class PricedBundle(CheckedBundle, Protocol):
    """A checked bundle with its legs and totals, as both pair and group checks give them."""

    @property
    def legs(self) -> Sequence[Leg]: ...
    @property
    def guaranteed_payout(self) -> Micros: ...
    @property
    def total_cost(self) -> Micros: ...
    @property
    def total_fees(self) -> Micros: ...


@dataclass(frozen=True)
class PaperTrade:
    id: str
    detection: Detection
    entry_ts: datetime
    status: TradeStatus
    legs: tuple[Leg, ...]
    size: MicroShares
    cost: Micros
    fees: Micros
    guaranteed_payout: Micros
    resolve_by_ts: datetime | None
    settled_ts: datetime | None = None
    settled_payout: Micros | None = None

    @property
    def capital(self) -> Micros:
        """What the trade locks up: everything paid, fees included."""
        return Micros(self.cost + self.fees)

    @property
    def guaranteed_profit(self) -> Micros:
        return Micros(self.guaranteed_payout - self.capital)


def enter_trade(
    detection: Detection,
    entry_ts: datetime,
    bundle: PricedBundle | None,
    markets: Mapping[str, Market],
    *,
    buffer: Micros,
    min_size: MicroShares,
) -> PaperTrade:
    """Enter at the entry scan's bundle, or record the chance as gone if it no longer pays."""
    if bundle is None or not bundle.is_flagged(buffer, min_size):
        return PaperTrade(
            detection.trade_id,
            detection,
            entry_ts,
            TradeStatus.GONE,
            (),
            MicroShares(0),
            Micros(0),
            Micros(0),
            Micros(0),
            None,
        )
    legs = tuple(bundle.legs)
    resolve_by = max(markets[leg.market_id].close_ts for leg in legs)
    return PaperTrade(
        id=detection.trade_id,
        detection=detection,
        entry_ts=entry_ts,
        status=TradeStatus.OPEN,
        legs=legs,
        size=bundle.size,
        cost=bundle.total_cost,
        fees=bundle.total_fees,
        guaranteed_payout=bundle.guaranteed_payout,
        resolve_by_ts=resolve_by,
    )


def leg_payout(leg: Leg, result: str) -> Micros:
    """$1 a share if the leg's outcome is the market's result, else nothing."""
    won = (result == "yes" and leg.outcome is Outcome.YES) or (
        result == "no" and leg.outcome is Outcome.NO
    )
    return Micros(leg.shares if won else 0)  # one micro-share pays one micro-dollar


def settle_trade(trade: PaperTrade, results: Mapping[str, str], now: datetime) -> PaperTrade:
    """Settle an open trade once every leg's market has resolved Yes or No.

    Returns the trade unchanged while any leg is unresolved. Paying less than the guarantee
    marks it broken: the claimed link allowed an outcome it said could not happen.
    """
    if trade.status is not TradeStatus.OPEN:
        return trade
    if any(results.get(leg.market_id) not in ("yes", "no") for leg in trade.legs):
        return trade
    payout = Micros(sum(leg_payout(leg, results[leg.market_id]) for leg in trade.legs))
    status = TradeStatus.SETTLED if payout >= trade.guaranteed_payout else TradeStatus.BROKEN
    return PaperTrade(
        trade.id,
        trade.detection,
        trade.entry_ts,
        status,
        trade.legs,
        trade.size,
        trade.cost,
        trade.fees,
        trade.guaranteed_payout,
        trade.resolve_by_ts,
        now,
        payout,
    )


@dataclass(frozen=True)
class TradeReturn:
    """A trade's guaranteed return, total and per year of capital locked until resolution."""

    capital: Micros
    profit: Micros
    lock_days: float
    total_return: float
    annualized_return: float


def guaranteed_return(trade: PaperTrade) -> TradeReturn | None:
    """The return locked in at entry, if held to the latest resolution; None if not entered.

    Annualized simply (total x 365 / days), not compounded: the money cannot be reinvested
    before the markets resolve, so compounding would overstate it.
    """
    if trade.status is TradeStatus.GONE or trade.resolve_by_ts is None or trade.capital <= 0:
        return None
    ends = trade.settled_ts if trade.settled_ts is not None else trade.resolve_by_ts
    lock_days = max((ends - trade.entry_ts).total_seconds() / SECONDS_PER_DAY, 1.0)
    payout = trade.settled_payout if trade.settled_payout is not None else trade.guaranteed_payout
    profit = Micros(payout - trade.capital)
    total = profit / trade.capital
    return TradeReturn(trade.capital, profit, lock_days, total, total * DAYS_PER_YEAR / lock_days)

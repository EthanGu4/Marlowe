"""Venue-neutral market and price records passed between ingest, storage and checks."""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from fractions import Fraction
from functools import cached_property

from marlowe.money import Micros, MicroShares


class Venue(StrEnum):
    KALSHI = "kalshi"
    POLYMARKET = "polymarket"


def market_id(venue: Venue, venue_market_id: str) -> str:
    """Marlowe's market key: the venue's own id, prefixed so ids never collide across venues."""
    return f"{venue}:{venue_market_id}"


class StrikeType(StrEnum):
    """How a numeric market's Yes outcome relates to its strike (Kalshi ``strike_type``)."""

    GREATER = "greater"  # value > floor
    GREATER_OR_EQUAL = "greater_or_equal"  # value >= floor
    LESS = "less"  # value < cap
    LESS_OR_EQUAL = "less_or_equal"  # value <= cap
    BETWEEN = "between"  # floor <= value <= cap, as Kalshi defines its buckets


@dataclass(frozen=True)
class Strike:
    """The numeric condition a ladder market resolves Yes on."""

    type: StrikeType
    floor: float | None
    cap: float | None


@dataclass(frozen=True)
class Market:
    """A binary market and the rules it resolves by.

    ``fee_rate`` is the venue's own fee parameter (Kalshi series ``fee_multiplier``,
    Polymarket ``feeSchedule.rate``); ``checks/fees.py`` turns it into a fee.

    ``outcome_label`` is what distinguishes this market within its event ("Atlanta", "800+
    strikeouts"). ``exclusive_event`` means the venue guarantees at most one market in the
    event resolves Yes (Kalshi ``mutually_exclusive``, Polymarket ``negRisk``).

    ``underlying`` names what a ladder market's strike is measured on, when one event holds
    several (one receiving-yards event lists every player). Rungs compare only within it.
    """

    id: str
    venue: Venue
    event_id: str
    event_title: str
    question: str
    rules_text: str
    category: str
    close_ts: datetime
    status: str
    result: str | None
    fee_rate: Fraction
    outcome_label: str
    exclusive_event: bool
    strike: Strike | None
    underlying: str

    @cached_property
    def rules_hash(self) -> str:
        """Fingerprint of the resolution rules. If the rules change, links must be rechecked.

        Cached: checks compare it for every link on every scan, millions of times a run.
        """
        return hashlib.sha256(self.rules_text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PriceLevel:
    """The best price on one side of a book and the size resting there."""

    price: Micros
    size: MicroShares


@dataclass(frozen=True)
class Snapshot:
    """Top of book for both outcomes of one market at one moment (UTC).

    Asks are what Marlowe may buy at; a missing level means nobody is quoting that side.
    """

    market_id: str
    ts: datetime
    yes_bid: PriceLevel | None
    yes_ask: PriceLevel | None
    no_bid: PriceLevel | None
    no_ask: PriceLevel | None
    volume: MicroShares | None


@dataclass(frozen=True)
class HistoryQuote:
    """A settled market's Yes bid and ask at one past moment, from the venue's own history.

    Sizes are not part of the venues' history, so these quotes score forecasts only; they
    never price a trade. None means that side of the book was empty.
    """

    market_id: str
    ts: datetime
    bid: Micros | None
    ask: Micros | None

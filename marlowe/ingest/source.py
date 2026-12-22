"""What every venue adapter produces, so the scan loop can treat venues alike."""

from dataclasses import dataclass
from typing import Protocol

from marlowe.market_data import Market, Snapshot, Venue


@dataclass(frozen=True)
class VenueScan:
    """One pass over a venue: the markets seen and a top-of-book snapshot for each."""

    venue: Venue
    markets: list[Market]
    snapshots: list[Snapshot]


class MarketSource(Protocol):
    """A venue adapter. ``scan`` reads public data only and never places orders."""

    venue: Venue

    async def scan(self) -> VenueScan: ...

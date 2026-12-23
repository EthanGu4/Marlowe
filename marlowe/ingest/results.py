"""How markets resolved: the results the paper desk settles against.

The scanner reads only open markets, so a market's result never arrives on its own. This
module asks each venue about the few markets the desk holds once their close time has passed:
a handful of requests per scan at most.

* Kalshi (``GET /markets/{ticker}``): ``status`` ``finalized`` (or ``settled``) with
  ``result`` ``yes`` or ``no``. Seen in a live response on 2026-12-23.
* Polymarket Gamma (``GET /markets?condition_ids=...``): ``closed`` with ``outcomePrices``
  exactly 1 and 0. Seen in a live response on 2026-12-23. Any other price split (a 50-50
  resolution, or a market closed but not yet resolved) is not treated as a result.
"""

import json
import logging
from collections.abc import Iterable
from typing import Any

from marlowe.ingest.http_client import JsonClient
from marlowe.market_data import Venue

logger = logging.getLogger(__name__)

KALSHI_DONE = {"finalized", "settled"}


def kalshi_result(market: dict[str, Any]) -> str | None:
    """'yes' or 'no' once a Kalshi market has settled; None before then."""
    result = market.get("result")
    if market.get("status") in KALSHI_DONE and result in ("yes", "no"):
        return str(result)
    return None


def _as_list(value: Any) -> list[str]:
    """Gamma sends some lists as JSON text."""
    return [str(item) for item in (json.loads(value) if isinstance(value, str) else value or [])]


def polymarket_result(market: dict[str, Any]) -> str | None:
    """'yes' or 'no' once a Polymarket Yes/No market has resolved cleanly; None otherwise."""
    if not market.get("closed"):
        return None
    outcomes = [outcome.lower() for outcome in _as_list(market.get("outcomes"))]
    prices = _as_list(market.get("outcomePrices"))
    if sorted(outcomes) != ["no", "yes"] or sorted(prices) != ["0", "1"]:
        return None
    return outcomes[prices.index("1")]


async def fetch_results(
    market_ids: Iterable[str], *, kalshi: JsonClient, gamma: JsonClient
) -> dict[str, str]:
    """Results for the markets that have resolved, keyed by Marlowe market id."""
    results: dict[str, str] = {}
    for market_id in sorted(set(market_ids)):
        venue, _, key = market_id.partition(":")
        try:
            if venue == Venue.KALSHI:
                body = await kalshi.get(f"/markets/{key}")
                result = kalshi_result(body.get("market", {}))
            elif venue == Venue.POLYMARKET:
                found = await gamma.get("/markets", params={"condition_ids": key})
                result = polymarket_result(found[0]) if found else None
            else:
                continue
        except Exception:  # one unreadable market must not stop the others settling
            logger.warning("Could not read the result of %s", market_id, exc_info=True)
            continue
        if result is not None:
            results[market_id] = result
    return results

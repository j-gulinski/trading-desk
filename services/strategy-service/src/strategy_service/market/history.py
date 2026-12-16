"""Market Data over HTTP: what each provider serves, history for warm-up and the watchlist."""

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from strategy_service.market.bars import (
    BARS, QUOTES, Freshness, ProviderBar, Quote, parse_bar, parse_event, parse_quote,
)

# A provider whose quotes are ticks gets bars built from them in these intervals; a longer
# interval would need more stored quotes than one history request reads.
TICK_INTERVALS = (0, 60, 300, 900)

# A history request can make Market Data fetch thousands of bars from the provider.
HISTORY_TIMEOUT_SECONDS = 30
WATCHLIST_TIMEOUT_SECONDS = 5


class MarketDataUnavailable(Exception):
    pass


def fetch_quotes(base_url: str, provider: str, symbol: str, since: datetime) -> list[Quote]:
    """The pair's stored quotes from `since`, oldest first; rows without a provider time are skipped."""
    query = urllib.parse.urlencode({"from": since.isoformat()})
    body = _get_json(f"{base_url}{_path('quotes', provider, symbol)}?{query}", HISTORY_TIMEOUT_SECONDS)
    try:
        # Market Data returns the newest first; reversing keeps equal times in arrival order.
        quotes = [parse_quote(provider, symbol, row) for row in reversed(body["rows"])]
    except (KeyError, TypeError, AttributeError) as error:
        raise MarketDataUnavailable(f"unexpected history response: {error!r}") from None
    return sorted((q for q in quotes if q is not None), key=lambda q: q.provider_timestamp)


def fetch_bars(base_url: str, provider: str, symbol: str, interval_seconds: int, limit: int,
               max_missing: int) -> list[ProviderBar]:
    """The newest closed provider bars, oldest first."""
    query = urllib.parse.urlencode(
        {"interval_seconds": interval_seconds, "limit": limit, "max_missing": max_missing},
    )
    body = _get_json(f"{base_url}{_path('bars', provider, symbol)}?{query}", HISTORY_TIMEOUT_SECONDS)
    try:
        bars = [parse_bar(row) for row in body["bars"]]
    except (KeyError, TypeError, AttributeError) as error:
        raise MarketDataUnavailable(f"unexpected bar history response: {error!r}") from None
    return [bar for bar in bars if bar is not None]


def data_kind(capabilities: dict, provider: str, interval_seconds: int) -> str | None:
    """BARS when the provider serves bars of the interval, QUOTES when bars can be built from its
    ticks, else None."""
    served = capabilities.get(provider) or {}
    if interval_seconds in served.get("bar_intervals", ()):
        return BARS
    if served.get("ticks") and interval_seconds in TICK_INTERVALS:
        return QUOTES
    return None


def intervals(capabilities: dict) -> dict[str, list[int]]:
    """The bar intervals a strategy can use with each provider."""
    return {
        provider: sorted(set(served.get("bar_intervals", ())) | set(TICK_INTERVALS if served.get("ticks") else ()))
        for provider, served in capabilities.items()
    }


def pair_freshness(base_url: str) -> dict[tuple[str, str], Freshness]:
    """Each served pair's freshness from Market Data's current snapshot."""
    body = _get_json(f"{base_url}/snapshot", WATCHLIST_TIMEOUT_SECONDS)
    try:
        events = [parse_event("market_tick", spot) for spot in body["spots"].values()]
    except (KeyError, TypeError, AttributeError) as error:
        raise MarketDataUnavailable(f"unexpected snapshot response: {error!r}") from None
    return {(event.provider, event.symbol): event.freshness for event in events if event is not None}


def provider_capabilities(base_url: str) -> dict:
    return _get_json(f"{base_url}/capabilities", WATCHLIST_TIMEOUT_SECONDS)


def _path(kind, provider, symbol):
    return "/{}/{}/{}/history".format(
        kind, urllib.parse.quote(provider, safe=""), urllib.parse.quote(symbol, safe=""),
    )


def watched_asset_class(base_url: str, provider: str, symbol: str) -> str | None:
    """The asset class of a pair the provider quotes for the watchlist, else None."""
    items = _get_json(f"{base_url}/watchlist", WATCHLIST_TIMEOUT_SECONDS)
    try:
        for item in items:
            if item["symbol"] == symbol and item["providers"].get(provider):
                return item["asset_class"]
    except (KeyError, TypeError, AttributeError) as error:
        raise MarketDataUnavailable(f"unexpected watchlist response: {error!r}") from None
    return None


def _get_json(url, timeout):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise MarketDataUnavailable(f"Market Data returned HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as error:
        raise MarketDataUnavailable(f"Market Data unavailable: {error}") from None

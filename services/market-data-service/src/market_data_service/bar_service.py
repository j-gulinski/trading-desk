"""Closed provider bars for any consumer: the stored bars, refreshed from the provider when the
newest ones are missing.

The provider's grid comes from the bars themselves: the next bar starts a whole number of
intervals after the newest stored start. That holds for session-aligned hours (AAPL at :30) and
for days, without a trading calendar. A gap the provider does not fill (a holiday, a late bar)
leaves the bars UNCONFIRMED rather than STALE.
"""

import threading
import time
from datetime import timedelta

from desk_runtime.logging_config import get_logger

from market_data_service import bar_store, feeds, quote_board
from market_data_service.config import settings

log = get_logger(settings.runtime.service_name)

FRESH = "FRESH"
UNCONFIRMED = "UNCONFIRMED"
MARKET_CLOSED = "MARKET_CLOSED"
STALE = "STALE"

# Twelve Data publishes a closed minute bar 30-45 s after it ends (measured December 2026), so a
# bar still missing is asked for again after this long.
REASK_SECONDS = 30

# (provider, symbol, interval) -> (what the provider was last asked about, monotonic time); a
# restart forgets it and costs one provider call per series
_asked = {}
_locks = {}
_locks_lock = threading.Lock()


def bar_history(provider, symbol, interval_seconds, limit, max_missing, now):
    """The newest `limit` closed bars with their freshness; (body, error, http_status).

    The provider is asked when fewer than `limit` bars are stored or more than `max_missing`
    bars are missing, once for each expected close; parallel requests for one series wait for
    the first.
    """
    feed = next((feed for feed in feeds.SYMBOL_FEEDS if feed.provider == provider), None)
    if feed is None:
        return None, f"unknown or unwired provider: {provider}", 404
    if interval_seconds not in feed.bar_intervals:
        return None, f"{provider} serves no {interval_seconds}-second bars", 409
    entry = _watched_entry(provider, symbol)
    if entry is None:
        return None, f"{symbol} is not on the {provider} watchlist", 409

    key = (provider, symbol, interval_seconds)
    with _lock(key):
        held = bar_store.latest(provider, symbol, interval_seconds, limit)
        market_open = feed.market_open(entry)
        expected = _expected_close(held, interval_seconds, now)
        missing = _missing(held, expected, interval_seconds)
        # Open or unknown market: ask for missing bars, again after REASK_SECONDS while they are
        # late. Closed market: ask until a call brings nothing newer, so the session's last bars
        # are in before it reopens.
        closed = market_open is False
        asked_about = held[-1]["end_time"] if closed and held else expected
        last = _asked.get(key)
        due = (last is None or last[0] != asked_about
               or (not closed and time.monotonic() - last[1] >= REASK_SECONDS))
        error = None
        if (len(held) < limit or missing > max_missing or closed) and due:
            count = limit if len(held) < limit else min(missing + 1, limit)
            bars, error, _ = feed.bars(entry, interval_seconds, count)
            if error is None:
                bar_store.store(bars)
                held = bar_store.latest(provider, symbol, interval_seconds, limit)
                expected = _expected_close(held, interval_seconds, now)
                missing = _missing(held, expected, interval_seconds)
                _asked[key] = (asked_about, time.monotonic())
            log.info("bar_history_refresh", provider=provider, symbol=symbol,
                     interval_seconds=interval_seconds, requested=count,
                     received=None if bars is None else len(bars), error=error)
    if not held and error is not None:
        return None, error, 503
    return {
        "provider": provider,
        "symbol": symbol,
        "interval_seconds": interval_seconds,
        "bars": held,
        "last_close": held[-1]["end_time"] if held else None,
        "expected_close": expected,
        "market_open": market_open,
        "freshness": _freshness(held, missing, max_missing, market_open, error),
        "error": error,
    }, None, 200


def capabilities():
    return {feed.provider: feed.capabilities() for feed in feeds.SYMBOL_FEEDS}


def _expected_close(held, interval_seconds, now):
    """The end of the newest bar that should be closed by `now`, in the stored bars' grid."""
    if not held:
        return None
    start = held[-1]["start_time"]
    steps = int((now - start).total_seconds() // interval_seconds)
    return max(held[-1]["end_time"], start + timedelta(seconds=steps * interval_seconds))


def _missing(held, expected, interval_seconds):
    if not held or expected is None:
        return 0
    return max(0, int((expected - held[-1]["end_time"]).total_seconds() // interval_seconds))


def _freshness(held, missing, max_missing, market_open, error):
    """FRESH when the bars reach the expected close within max_missing, whatever the market
    state; otherwise why not."""
    if held and missing <= max_missing:
        return FRESH
    if error is not None:
        return STALE
    if market_open is False:
        return MARKET_CLOSED
    return UNCONFIRMED


def _lock(key):
    with _locks_lock:
        return _locks.setdefault(key, threading.Lock())


def _watched_entry(provider, symbol):
    """The symbol's served entry when the provider's watchlist holds it, or None; the served
    set is read again before giving up."""
    entry = quote_board.active_entry(symbol)
    if entry is None or provider not in entry.watched_by:
        quote_board.reload()
        entry = quote_board.active_entry(symbol)
    return entry if entry is not None and provider in entry.watched_by else None

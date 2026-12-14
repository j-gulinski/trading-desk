import math
import threading
from datetime import timedelta

from market_data_service import feeds, quote_board, quote_store, watchlist
from market_data_service.config import QUOTE_HISTORY_RANGE_LIMIT, settings
from desk_domain.providers import supports_minute_bars
from desk_runtime.logging_config import get_logger

log = get_logger(settings.runtime.service_name)

BAR_LENGTH = timedelta(minutes=1)

# (provider, symbol) -> the earliest `from` this process has backfilled the pair from. A closed
# market leaves minutes without bars, so held rows alone cannot tell a backfilled range from a
# missing one; a restart forgets it and costs one provider call per pair.
_backfilled = {}
_backfill_locks = {}
_backfill_locks_lock = threading.Lock()


def get_quote_history(provider, symbol, limit, include_raw=False):
    return quote_store.quote_history(provider, symbol, limit, include_raw)


def get_quote_history_since(provider, symbol, since, now, include_raw=False):
    """The pair's stored quotes observed at or after `since` (within the range limit before
    `now`), newest first, after filling the minutes before its oldest stored one from a
    provider with minute bars."""
    backfill = _backfill(provider, symbol, since, now)
    history = quote_store.quote_history(
        provider, symbol, QUOTE_HISTORY_RANGE_LIMIT + 1, include_raw, since,
    )
    rows = history["rows"]
    return {
        **history,
        "rows": rows[:QUOTE_HISTORY_RANGE_LIMIT],
        "from": since,
        "truncated": len(rows) > QUOTE_HISTORY_RANGE_LIMIT,
        "backfill": backfill,
    }


def _backfill(provider, symbol, since, now):
    """Fills a watched pair's minutes from `since` to its oldest stored one with one provider
    call, unless it holds them already or this process has backfilled it from `since` or
    earlier. Newer minutes arrive with the regular poll."""
    if not supports_minute_bars(provider):
        return _backfill_result(skipped=f"{provider} does not serve one-minute bars")
    entry = _watched_entry(provider, symbol)
    if entry is None:
        return _backfill_result(skipped=f"{symbol} is not on the {provider} watchlist")
    # one lock per watched pair: a symbol nobody watches leaves no state behind
    key = (provider, symbol)
    with _backfill_lock(key):
        if _covered(key, since):
            return _backfill_result(skipped="minutes already held")
        minutes = max(1, math.ceil((now - since) / BAR_LENGTH))
        bars, error, _ = feeds.QUOTE_FEEDS[provider].minute_bars(entry, minutes)
        if error is None:
            added = quote_store.store_history(
                [bar for bar in bars if bar.provider_timestamp >= since],
            )
            _backfilled[key] = min(since, _backfilled.get(key, since))
            result = _backfill_result(requested=minutes, added=added)
        else:
            result = _backfill_result(requested=minutes, error=error)
    (log.info if error is None else log.warning)(
        "history_backfill", provider=provider, symbol=symbol, since=since.isoformat(), **result,
    )
    return result


def _backfill_result(skipped=None, requested=0, added=0, error=None):
    return {"skipped": skipped, "requested": requested, "added": added, "error": error}


def _backfill_lock(key):
    with _backfill_locks_lock:
        return _backfill_locks.setdefault(key, threading.Lock())


def _covered(key, since):
    backfilled = _backfilled.get(key)
    if backfilled is not None and backfilled <= since:
        return True
    oldest = quote_store.oldest_provider_time(*key, since)
    return oldest is not None and oldest <= since + BAR_LENGTH


def _watched_entry(provider, symbol):
    """The symbol's served entry when the provider's watchlist holds it, or None; the served
    set is read again before giving up."""
    entry = quote_board.active_entry(symbol)
    if entry is None or provider not in entry.watched_by:
        quote_board.reload()
        entry = quote_board.active_entry(symbol)
    return entry if entry is not None and provider in entry.watched_by else None


def list_watchlist():
    return watchlist.list_items(feeds.WATCHLIST_PROVIDERS)


def _refresh_added_feeds(symbol, providers):
    for provider in providers:
        _, error, _ = feeds.refresh_symbol(symbol, provider)
        log.info(
            "watchlist_add_refresh",
            symbol=symbol,
            provider=provider,
            outcome="ok" if error is None else error,
        )


def add_watchlist_item(body):
    item, error, status = watchlist.add_item(
        body.get("symbol"),
        body.get("asset_class"),
        body.get("currency"),
        feeds.WATCHLIST_PROVIDERS,
        body.get("providers"),
        body.get("name"),
        body.get("market"),
    )
    if error is not None:
        return None, error, status
    quote_board.reload()
    # Daemon: a one-off provider refresh that the poll threads repeat anyway; it must not hold
    # shutdown for a provider timeout.
    threading.Thread(
        target=_refresh_added_feeds,
        args=(item["symbol"], item["added_providers"]),
        name=f"watchlist-refresh-{item['symbol']}",
        daemon=True,
    ).start()
    log.info(
        "watchlist_symbol_added",
        symbol=item["symbol"],
        asset_class=item["asset_class"],
        providers=[provider for provider, enabled in item["providers"].items() if enabled],
    )
    return item, None, status


def remove_watchlist_item(symbol, provider=None):
    result, error, status = watchlist.remove_item(symbol, provider)
    if error is not None:
        return None, error, status
    quote_board.reload()
    normalized = symbol.strip().upper()
    entry = quote_board.active_entry(normalized)
    released = [
        name for name in result["dropped"]
        if entry is None or not entry.serves(name)
    ]
    log.info(
        "watchlist_symbol_removed",
        symbol=normalized,
        provider=provider,
        released=released,
        remaining=result["remaining"],
    )
    return {
        "symbol": normalized,
        "removed_providers": result["dropped"],
        "remaining_providers": result["remaining"],
        "still_polled": [name for name in result["dropped"] if name not in released],
    }, None, status


def refresh(symbol, provider=None):
    if not symbol:
        return None, "symbol is required", 400
    tick, error, status = feeds.refresh_symbol(symbol, provider)
    if error is not None:
        log.warning(
            "manual_refresh_rejected",
            symbol=symbol,
            provider=provider,
            reason=error,
        )
        return None, error, status
    log.info("manual_refresh", symbol=symbol, provider=provider)
    return tick, None, status

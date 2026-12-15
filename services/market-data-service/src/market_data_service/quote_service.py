import threading

from market_data_service import feeds, quote_board, quote_store, watchlist
from market_data_service.config import QUOTE_HISTORY_RANGE_LIMIT, settings
from desk_runtime.logging_config import get_logger

log = get_logger(settings.runtime.service_name)


def get_quote_history(provider, symbol, limit, include_raw=False):
    return quote_store.quote_history(provider, symbol, limit, include_raw)


def get_quote_history_since(provider, symbol, since, include_raw=False):
    """The pair's stored quotes observed at or after `since`, newest first, up to the range limit."""
    history = quote_store.quote_history(
        provider, symbol, QUOTE_HISTORY_RANGE_LIMIT + 1, include_raw, since,
    )
    rows = history["rows"]
    return {
        **history,
        "rows": rows[:QUOTE_HISTORY_RANGE_LIMIT],
        "from": since,
        "truncated": len(rows) > QUOTE_HISTORY_RANGE_LIMIT,
    }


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

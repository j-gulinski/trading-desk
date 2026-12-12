"""Which provider:symbol rows are served; the one path that stores, publishes and removes them.

Whether a quote is newer than the last accepted one is decided in memory, so a tick is published
without waiting for the database; the board rows and their snapshots follow on the quote writer.
The served set is read from the database on its own thread; the feeds read it from memory.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
import threading

from desk_domain.active_set import load_active_set
from desk_domain.quotes import quote_market, quote_name, quote_state, wire_tick
from desk_runtime.background_writer import BackgroundWriter
from desk_runtime.functions import utcnow
from desk_runtime.lifecycle import stopping, wait_for_stop
from desk_runtime.logging_config import get_logger
from market_data_service import official_fixing_set, quote_store
from market_data_service.config import (
    ACTIVE_SET_REFRESH_SECONDS,
    QUOTE_WRITER_FLUSH_SECONDS,
    RETENTION_SWEEP_INTERVAL_SECONDS,
    settings,
)
from market_data_service.providers.base import ProviderDataError
from market_data_service.publisher import publish_quote, publish_removal

log = get_logger(settings.runtime.service_name)


@dataclass(frozen=True)
class ServedSet:
    """Active symbols (watchlist, open trades, benchmark) and official fixings."""

    active: dict
    fixings: dict

    def serves(self, provider, symbol):
        if provider in self.fixings:
            return symbol in self.fixings[provider]
        entry = self.active.get(symbol)
        return entry is not None and entry.serves(provider)

    def origin(self, provider, symbol):
        if provider in self.fixings:
            return {"watched": False, "held": False, "benchmark": False, "reference": True}
        return {**self.active[symbol].origin(provider), "reference": False}

    def keys(self):
        keys = {(provider, symbol) for provider, symbols in self.fixings.items() for symbol in symbols}
        keys.update(
            (provider, entry.symbol)
            for entry in self.active.values()
            for provider in entry.providers
            if entry.serves(provider)
        )
        return keys


_served = ServedSet({}, {})
_reload_lock = threading.Lock()
_key_locks = {}
_key_locks_lock = threading.Lock()
# (provider, symbol) -> (provider_timestamp, received_at) of the last accepted quote; changed
# only under the key's lock.
_accepted = {}
# (provider, symbol) -> (quote, classifier) of the last published quote, set under the key's lock
# before its event id is taken, so /snapshot holds every tick up to its watermark.
_published = {}

# A board write replaces the one still waiting for the same provider:symbol.
writer = BackgroundWriter(
    "quote-writer",
    quote_store.write_board,
    key=lambda item: (item.provider, item.symbol),
    flush_interval=QUOTE_WRITER_FLUSH_SECONDS,
)


@contextmanager
def _locked(provider, symbol):
    with _key_locks_lock:
        lock = _key_locks.setdefault((provider, symbol), threading.Lock())
    with lock:
        yield


def reload():
    """Reads the served set from the database and removes rows that are no longer served."""
    global _served
    with _reload_lock:
        fresh = ServedSet(load_active_set(), official_fixing_set.official_fixing_board_symbols())
        dropped = _served.keys() - fresh.keys()
        _served = fresh
        _remove(dropped)


def reload_loop():
    """Reads the served set again every ACTIVE_SET_REFRESH_SECONDS after the startup read."""
    while not wait_for_stop(ACTIVE_SET_REFRESH_SECONDS):
        try:
            reload()
        except Exception:
            log.exception("served_set_reload_failed")


def active_entry(symbol):
    return _served.active.get(symbol)


def entries_for(provider):
    return [entry for entry in _served.active.values() if entry.serves(provider)]


def fixing_symbols(provider):
    return _served.fixings.get(provider, frozenset())


def accepted_provider_time(provider, symbol):
    """Provider time of the pair's last accepted quote, or None."""
    accepted = _accepted.get((provider, symbol))
    return None if accepted is None else accepted[0]


def seed_clocks():
    """Accepts nothing older than the stored board rows; runs at startup before the feeds."""
    _accepted.clear()
    _accepted.update(quote_store.board_clocks())
    log.info("quote_clocks_seeded", rows=len(_accepted))


def older_than_accepted(accepted, quote):
    """True when quote is not newer than the accepted (provider_timestamp, received_at): an older
    or missing provider time loses; at an equal provider time, the later receive time wins."""
    if accepted is None:
        return False
    provider_timestamp, received_at = accepted
    if provider_timestamp is not None and (
        quote.provider_timestamp is None or quote.provider_timestamp < provider_timestamp
    ):
        return True
    return quote.provider_timestamp == provider_timestamp and quote.received_at <= received_at


def store_and_publish(quotes, classifier):
    """Publishes each of one served pair's quotes (oldest first) that is newer than the last
    accepted one and queues them for the board; returns the last tick. Raises ProviderDataError
    when the pair is not served or no quote is newer."""
    provider, symbol = quotes[0].provider, quotes[0].symbol
    key = (provider, symbol)
    with _locked(provider, symbol):
        served = _served
        if not served.serves(provider, symbol):
            raise ProviderDataError(provider, f"{symbol} is no longer served by {provider}")
        origin = served.origin(provider, symbol)
        accepted, tick = [], None
        try:
            for quote in quotes:
                if older_than_accepted(_accepted.get(key), quote):
                    continue
                tick = wire_tick(quote, classifier, origin, reference=origin["reference"])
                _accepted[key] = (quote.provider_timestamp, quote.received_at)
                _published[key] = (quote, classifier)
                accepted.append(quote)
                publish_quote(tick)
        finally:
            # every accepted quote reaches the board, also when a later one fails
            if accepted:
                writer.put(quote_store.BoardWrite(provider, symbol, tuple(accepted), classifier))
        if not accepted:
            raise ProviderDataError(
                provider, f"older observation for {symbol} ignored; current row retained",
            )
    return tick


def board_rows():
    """Board rows that are still served, with why each one is on the board. A published quote
    newer than its stored row (or without one yet) takes the row's place."""
    served = _served
    stored = {(row["provider"], row["symbol"]): row for row in quote_store.board_rows()}
    published = _published.copy()
    rows = []
    for key in sorted(stored.keys() | published.keys()):
        if not served.serves(*key):
            continue
        row = _newest_row(stored.get(key), published.get(key))
        rows.append({**row, **quote_state(row), "event_time": row["received_at"],
                     **served.origin(*key)})
    return rows


def _newest_row(stored, published):
    if published is None:
        return stored
    quote, classifier = published
    stored_clock = None if stored is None else (stored["provider_timestamp"], stored["received_at"])
    if older_than_accepted(stored_clock, quote):
        return stored
    return {
        **{field: getattr(quote, field)
           for field in quote_store.QUOTE_FIELDS + quote_store.BOARD_EXTRA_FIELDS},
        **{field: classifier.get(field) for field in quote_store.CLASSIFIER_FIELDS},
        "latest_snapshot_id": None if stored is None else stored["latest_snapshot_id"],
        "name": quote_name(quote.symbol, quote.raw_payload),
        "market": quote_market(quote.symbol, quote.asset_class, quote.raw_payload),
    }


def remove_strays():
    """Deletes stored board rows that nobody serves any more."""
    served = _served
    removed = _remove(
        ((row["provider"], row["symbol"])
         for row in quote_store.board_rows()
         if not served.serves(row["provider"], row["symbol"])),
        stored=True,
    )
    if removed:
        log.info("board_strays_swept", rows=removed)


def _remove(keys, stored=False):
    """Removes the rows of keys that are not served. Without `stored` (keys read from the
    database) a key without an accepted quote is taken to have no row."""
    removed = 0
    for provider, symbol in sorted(keys):
        with _locked(provider, symbol):
            if _served.serves(provider, symbol):
                continue
            accepted = _accepted.pop((provider, symbol), None) is not None
            _published.pop((provider, symbol), None)
            if not (accepted or stored):
                continue
            writer.put(quote_store.BoardWrite(provider, symbol))
            publish_removal([{"provider": provider, "symbol": symbol}])
        removed += 1
    return removed


def _expire_snapshots():
    retention_days = settings.snapshot_retention_days
    deleted = quote_store.delete_snapshots_before(utcnow() - timedelta(days=retention_days))
    log.info("snapshot_retention_swept", deleted=deleted, retention_days=retention_days)


def retention_loop():
    while not stopping():
        for sweep in (_expire_snapshots, remove_strays):
            try:
                sweep()
            except Exception:
                log.exception("retention_sweep_failed", sweep=sweep.__name__)
        wait_for_stop(RETENTION_SWEEP_INTERVAL_SECONDS)

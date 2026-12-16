"""Twelve Data quotes: each quote is the close of a finished one-minute bar.

The provider's /quote can report a new minute with the previous minute's price, so the feed
reads time_series instead and turns every closed bar into an ordinary desk quote, stamped
with the end of its minute. The rest of the system sees one kind of observation: the board,
quote history and the market-data stream carry the same minute closes.
"""

import math
import time
from dataclasses import replace
from datetime import datetime, timezone
from datetime import time as day_time
from functools import partial

from desk_domain.providers import TWELVE_DATA
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger
from sqlalchemy.exc import SQLAlchemyError

from market_data_service import quote_board, quote_store
from market_data_service.config import (
    FRESHNESS_THRESHOLD_MULTIPLIER,
    TRANSIENT_ERROR_BACKOFF_SECONDS,
    settings,
)
from market_data_service.provider_runtime import ProviderRuntime
from market_data_service.providers.base import ProviderDataError
from market_data_service.providers.twelve_data.client import TwelveDataClient
from market_data_service.providers.twelve_data.normalizer import (
    BAR_LENGTH,
    exchange_zone,
    normalize_bars,
    normalize_closed_bars,
    normalize_search_results,
)
from market_data_service.symbol_quote_feed import SymbolQuoteFeed

log = get_logger(settings.runtime.service_name)

# one time_series request returns at most this many bars and costs one credit per symbol
# whatever its size
TIME_SERIES_MAX_BARS = 5000
# bar_interval_seconds -> time_series interval
BAR_INTERVALS = {60: "1min", 300: "5min", 900: "15min", 3600: "1h", 86400: "1day"}
# bars read for a symbol without an accepted minute (first poll after start or after it is served)
FIRST_READ_BARS = 60
# market_state names of pairs; an equity uses the exchange named in its time_series meta
PAIR_MARKETS = {"FX": "PHYSICAL CURRENCY", "COMMODITY": "COMMODITY"}
# market_state is read again when the first known market opens or closes, within these bounds
MARKET_STATE_MIN_SECONDS = 60
MARKET_STATE_MAX_SECONDS = 3600


def bars_to_read(since, now):
    """Bars that cover every minute after the last accepted one, plus the still-open minute."""
    if since is None:
        return FIRST_READ_BARS
    minutes = math.ceil((now - since).total_seconds() / 60)
    return max(2, min(minutes + 1, TIME_SERIES_MAX_BARS))


def unseen_bars(bars, since):
    """Closed bars after the last accepted minute, oldest first; without one, the newest again.

    A repeated bar refreshes the board's receipt time and market state while the market
    is closed. Its provider timestamp still identifies the original observation.
    """
    fresh = [bar for bar in bars if since is None or bar.provider_timestamp > since]
    return fresh or bars[-1:]


def with_previous_close(bars, zone, carried):
    """Gives each bar the last close of the previous trading day in `zone`.

    `carried` is (day, previous_close, last_close) after the bars seen earlier, or None.
    Returns the bars and the value to carry into the next call.
    """
    day, previous, last = carried or (None, None, None)
    stamped = []
    for bar in bars:
        bar_day = (bar.provider_timestamp - BAR_LENGTH).astimezone(zone).date()
        if day is not None and bar_day > day:
            previous = last
        if day is None or bar_day >= day:
            day, last = bar_day, bar.last
        stamped.append(replace(bar, previous_close=previous))
    return stamped, (day, previous, last)


def parse_market_state(payload, names):
    """is_market_open per market name, and seconds until the first of them opens or closes."""
    states, changes = {}, []
    for item in payload if isinstance(payload, list) else []:
        name = str(item.get("name") or "").upper()
        if name not in names or name in states:
            continue
        is_open = bool(item.get("is_market_open"))
        states[name] = is_open
        seconds = _seconds(item.get("time_to_close" if is_open else "time_to_open"))
        if seconds is not None:
            changes.append(seconds)
    return states, min(changes, default=None)


def _seconds(clock):
    try:
        hours, minutes, seconds = (int(part) for part in str(clock).split(":"))
    except (TypeError, ValueError):
        return None
    return hours * 3600 + minutes * 60 + seconds


class TwelveDataFeed(SymbolQuoteFeed):
    """Minute closes for equities, FX and commodities in batches paced to the daily credit budget.

    Its quotes are closes of finished minutes, not ticks; strategies read its bars instead.
    """

    ticks = False
    bar_intervals = tuple(BAR_INTERVALS)

    def __init__(self, *args):
        super().__init__(*args)
        self._markets = {}        # symbol -> market_state name
        self._zones = {}          # symbol -> exchange time zone, for the trading day
        self._market_open = {}    # market_state name -> is_market_open
        self._state_due = 0.0     # monotonic time of the next market_state read
        self._closes = {}         # symbol -> carried previous-close state

    def fetch(self, entries):
        symbols = {
            self.client.provider_symbol(entry.symbol, entry.asset_class): entry
            for entry in entries
        }
        now = utcnow()
        outputsize = max(
            bars_to_read(quote_board.accepted_provider_time(self.provider, entry.symbol), now)
            for entry in entries
        )
        payload = self.client.time_series(list(symbols), outputsize)
        if len(symbols) == 1:
            payload = {next(iter(symbols)): payload}
        payloads = {}
        for provider_symbol, entry in symbols.items():
            series = payload.get(provider_symbol)
            payloads[entry.symbol] = series
            meta = series.get("meta") if isinstance(series, dict) else None
            if isinstance(meta, dict):
                self._markets[entry.symbol] = (
                    PAIR_MARKETS.get(entry.asset_class) or str(meta.get("exchange") or "").upper()
                )
                self._zones[entry.symbol] = exchange_zone(meta.get("exchange_timezone"))
        self._refresh_market_state()
        return payloads

    def normalize(self, entry, payload, received_at):
        bars = normalize_closed_bars(entry.symbol, entry.asset_class, entry.currency, payload, received_at)
        if not bars:
            raise ProviderDataError(TWELVE_DATA, f"no closed bar for {entry.symbol}")
        fresh = unseen_bars(bars, quote_board.accepted_provider_time(self.provider, entry.symbol))
        zone = self._zones.get(entry.symbol, timezone.utc)
        carried = self._closes.get(entry.symbol) or self._carried_from_history(entry, fresh[0], zone)
        stamped, closes = with_previous_close(fresh, zone, carried)
        if carried is not None:
            self._closes[entry.symbol] = closes
        return stamped

    def minute_bars(self, entry, payload, received_at):
        return normalize_bars(entry.symbol, entry.asset_class, entry.currency, 60, payload, received_at)

    def _carried_from_history(self, entry, first_bar, zone):
        """The previous trading day's last stored close, before this feed has seen a day change.

        The one database read on the poll thread, at a symbol's first poll after start or after
        it is served. When quote history cannot be read, returns None: these bars go out without
        a previous close and the next poll reads history again.
        """
        day = (first_bar.provider_timestamp - BAR_LENGTH).astimezone(zone).date()
        day_start = datetime.combine(day, day_time(0), tzinfo=zone).astimezone(timezone.utc)
        try:
            previous = quote_store.last_price_before(self.provider, entry.symbol, day_start)
        except SQLAlchemyError as error:
            log.warning("previous_close_unavailable", provider=self.provider, symbol=entry.symbol,
                        error=type(error).__name__)
            return None
        return day, previous, None

    def _refresh_market_state(self):
        names = set(self._markets.values()) - {""}
        if not names or (time.monotonic() < self._state_due and names <= self._market_open.keys()):
            return
        payload = self._request(self.client.market_state, "market_state_unavailable")
        if payload is None:
            self._state_due = time.monotonic() + MARKET_STATE_MIN_SECONDS
            return
        states, change_in = parse_market_state(payload, names)
        self._market_open = states
        wait = MARKET_STATE_MAX_SECONDS if change_in is None else change_in + 5
        self._state_due = time.monotonic() + min(max(wait, MARKET_STATE_MIN_SECONDS), MARKET_STATE_MAX_SECONDS)

    def _paced_interval(self):
        symbols = max(1, len(self.entries()))
        return max(
            settings.twelve_data_poll_seconds,
            round(settings.provider_active_window_seconds * symbols / settings.twelve_data_daily_budget),
        )

    def cadence_seconds(self, entry):
        return self._paced_interval()

    def classifier(self, entry):
        stale_after = FRESHNESS_THRESHOLD_MULTIPLIER * self._paced_interval()
        return {
            "stale_after_seconds": stale_after,
            "closed_stale_after_seconds": stale_after,
            "market_open": self._market_open.get(self._markets.get(entry.symbol)),
        }

    def poll(self, entries):
        ticks, error = super().poll(entries)
        if ticks is None and self.runtime.cooldown_seconds_left() <= 0:
            self.runtime.transient_error(error, TRANSIENT_ERROR_BACKOFF_SECONDS)
        return ticks, error

    def poll_round(self, entries):
        due = self.schedule.due_entries(entries)
        for start in range(0, len(due), settings.twelve_data_budget_per_minute):
            chunk = due[start:start + settings.twelve_data_budget_per_minute]
            ticks, _, _ = self.runtime.budgeted_call(partial(self.poll, chunk), cost=len(chunk))
            if ticks is None:
                break
            interval = self._paced_interval()
            for position, entry in enumerate(chunk, start=start):
                self.schedule.defer(entry.symbol, interval + round(position * interval / len(due)))

    def bars(self, entry, interval_seconds, count):
        """The last `count` closed bars of the interval, oldest first; (bars, error, http_status)."""
        provider_symbol = self.client.provider_symbol(entry.symbol, entry.asset_class)
        # one bar more than asked, because the newest one is usually still running
        outputsize = min(count + 1, TIME_SERIES_MAX_BARS)

        def fetch():
            payload = self.client.time_series(
                [provider_symbol], outputsize, BAR_INTERVALS[interval_seconds],
            )
            return normalize_bars(
                entry.symbol, entry.asset_class, entry.currency, interval_seconds, payload, utcnow(),
            )

        bars, error, status = self.runtime.call(
            fetch, "bars_unavailable", symbol=entry.symbol, interval_seconds=interval_seconds,
        )
        if bars is None:
            return None, error, status
        return bars[-count:], None, 200

    def market_open(self, entry):
        return self._market_open.get(self._markets.get(entry.symbol))

    def search(self, query):
        payload = self._request(
            lambda: self.client.search(query), "symbol_search_unavailable", query=query,
        )
        return None if payload is None else normalize_search_results(payload)

    def market_states(self, symbols):
        states = [self._market_open.get(self._markets.get(symbol)) for symbol in symbols]
        return {
            "open": sum(state is True for state in states),
            "closed": sum(state is False for state in states),
            "unknown": sum(state is None for state in states),
        }

    def strategy(self):
        on_pace = self.runtime.credits_left_today() >= 1
        cadence = self._paced_interval()
        entries = self.entries()
        symbols = len(entries)
        due = self.schedule.due_entries(entries)
        next_cost = min(len(due), settings.twelve_data_budget_per_minute) if due else 1
        schedule_wait = self.schedule.next_due_seconds(entries)
        next_batch = (
            None if schedule_wait is None
            else max(schedule_wait, self.runtime.budget_wait_seconds(next_cost))
        )
        if next_batch is None:
            description = "no symbols on the daily ledger"
        else:
            description = (
                f"next batch in {next_batch}s · cadence {round(cadence / 60)} min "
                f"({symbols} {'symbol' if symbols == 1 else 'symbols'} on the daily ledger)"
            )
        if not on_pace:
            description += " — holding for daily pace"
        return {
            "mode": "BATCHED_DAILY_LEDGER",
            "poll_seconds": settings.twelve_data_poll_seconds,
            "batch_size": settings.twelve_data_budget_per_minute,
            "daily_budget": settings.twelve_data_daily_budget,
            "current_cadence_seconds": cadence,
            "next_batch_seconds": next_batch,
            "symbol_count": symbols,
            "on_pace": on_pace,
            "description": description,
        }


feed = TwelveDataFeed(
    TWELVE_DATA,
    ProviderRuntime(
        TWELVE_DATA,
        bool(settings.twelve_data_api_key),
        per_minute=settings.twelve_data_budget_per_minute,
        per_day=settings.twelve_data_daily_budget,
        provider_minute_limit=settings.twelve_data_provider_limit_per_minute,
        provider_daily_limit=settings.twelve_data_provider_limit_per_day,
    ),
    TwelveDataClient(settings.twelve_data_api_key),
)

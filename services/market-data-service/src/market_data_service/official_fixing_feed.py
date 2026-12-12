import math
import time
from abc import ABC, abstractmethod
from datetime import timedelta

from desk_runtime.logging_config import get_logger
from market_data_service import quote_board
from market_data_service.config import (
    OFFICIAL_FIXING_FEED_INTERVAL_SECONDS,
    OFFICIAL_FIXING_FEED_RECHECK_SECONDS,
    settings,
)
from market_data_service.providers.base import ProviderDataError

log = get_logger(settings.runtime.service_name)


def stale_after_seconds(as_of_date):
    """Seconds from 00:00 UTC of a fixing's date until it is stale: 00:00 UTC after the next
    business day (Mon-Fri), by which that day's fixing has been published. Holidays are unknown."""
    day = as_of_date + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return (day + timedelta(days=1) - as_of_date).days * 86400


class OfficialFixingFeed(ABC):
    """Polls one official fixing table at a fixed interval."""

    def __init__(self, provider, runtime, client):
        self.provider = provider
        self.runtime = runtime
        self.client = client
        self._last_fetch = None
        self._latest_as_of = None

    @abstractmethod
    def fetch(self, symbols):
        """Reference quotes published for symbols."""

    def request_cost(self, symbols):
        return 1

    def symbols(self):
        return quote_board.fixing_symbols(self.provider)

    def active_symbols(self):
        return sorted(self.symbols())

    def _classifier(self, as_of_date):
        return {
            "stale_after_seconds": stale_after_seconds(as_of_date),
            "closed_stale_after_seconds": None,
            "market_open": None,
        }

    def _store_round(self, quotes):
        ticks = {}
        for quote in quotes:
            as_of = quote.provider_timestamp.date()
            try:
                ticks[quote.symbol] = quote_board.store_and_publish([quote], self._classifier(as_of))
            except ProviderDataError as error:
                log.info("official_fixing_not_stored", provider=self.provider,
                         symbol=quote.symbol, detail=error.detail)
                continue
            if self._latest_as_of is None or as_of > self._latest_as_of:
                self._latest_as_of = as_of
        return ticks

    def _fetch_round(self):
        self._last_fetch = time.monotonic()
        symbols = self.active_symbols()
        cost = self.request_cost(symbols)
        quotes, error, _ = self.runtime.call(
            lambda: self.fetch(symbols), "official_fixing_unavailable", cost=cost, calls=cost,
        )
        if quotes is None:
            return {}, error
        ticks = self._store_round(quotes)
        self.runtime.record_success()
        return ticks, None

    def _next_round_seconds(self):
        """Seconds until the next scheduled round; 0 when it is due."""
        last_fetch = self._last_fetch
        if last_fetch is None:
            return 0
        return max(0, last_fetch + OFFICIAL_FIXING_FEED_INTERVAL_SECONDS - time.monotonic())

    def poll_due(self):
        """The poll job: fetches the table when it is due; returns seconds until it looks again."""
        # paused by a cooldown: poll nothing
        if self.runtime.cooldown_seconds_left() > 0:
            return OFFICIAL_FIXING_FEED_RECHECK_SECONDS
        if self._next_round_seconds() == 0:
            self._fetch_round()
        return OFFICIAL_FIXING_FEED_RECHECK_SECONDS

    def refresh_symbol(self, symbol):
        """Fetches the fixing table now; returns (tick, error, http_status)."""
        if symbol not in self.symbols():
            quote_board.reload()
        if symbol not in self.symbols():
            return None, f"{symbol} is not in the {self.provider} reference set", 404
        unavailable = self.runtime.unavailable()
        if unavailable is not None:
            return None, unavailable, 503
        ticks, error = self._fetch_round()
        tick = ticks.get(symbol)
        if tick is None:
            return None, error or f"{self.provider} has not published {symbol}", 502
        return tick, None, 200

    def strategy(self):
        next_seconds = math.ceil(self._next_round_seconds())
        interval_minutes = OFFICIAL_FIXING_FEED_INTERVAL_SECONDS // 60
        next_text = f"next in {math.ceil(next_seconds / 60)} min" if next_seconds else "due now"
        return {
            "mode": "FIXED_INTERVAL",
            "interval_seconds": OFFICIAL_FIXING_FEED_INTERVAL_SECONDS,
            "next_fetch_seconds": next_seconds,
            "last_as_of": str(self._latest_as_of) if self._latest_as_of else None,
            "description": f"fixings every {interval_minutes} min · {next_text}",
        }

    def runtime_snapshot(self):
        return {
            **self.runtime.snapshot(self.active_symbols()),
            "strategy": self.strategy(),
        }

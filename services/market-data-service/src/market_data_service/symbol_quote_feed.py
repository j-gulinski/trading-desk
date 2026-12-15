import time
from abc import ABC, abstractmethod
from functools import partial

from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger

from market_data_service import quote_board
from market_data_service.config import QUOTE_FEED_RECHECK_SECONDS, settings
from market_data_service.providers.base import ProviderDataError

log = get_logger(settings.runtime.service_name)


class PollSchedule:
    """When each symbol is next due. Tier 1 (open trades, benchmark) polls first."""

    def __init__(self):
        self._due = {}

    def due_entries(self, entries):
        now = time.monotonic()
        return sorted(
            (entry for entry in entries if self._due.get(entry.symbol, 0) <= now),
            key=lambda entry: (entry.tier, entry.symbol),
        )

    def defer(self, symbol, seconds):
        self._due[symbol] = time.monotonic() + seconds

    def next_due_seconds(self, entries):
        due = [self._due.get(entry.symbol, 0) for entry in entries]
        return None if not due else max(0, round(min(due) - time.monotonic()))

    def keep_only(self, entries):
        keep = {entry.symbol for entry in entries}
        for symbol in list(self._due):
            if symbol not in keep:
                del self._due[symbol]


class SymbolQuoteFeed(ABC):
    """Polls one provider for every watchlist, open-trade and benchmark symbol it serves.

    `ticks` says its quotes are observations at their own time, usable to build bars;
    `bar_intervals` lists the closed bars, in seconds, that `bars` fetches from the provider.
    """

    ticks = True
    bar_intervals = ()

    def __init__(self, provider, runtime, client):
        self.provider = provider
        self.runtime = runtime
        self.client = client
        self.schedule = PollSchedule()

    @abstractmethod
    def fetch(self, entries):
        """Provider payloads by symbol, from one request."""

    @abstractmethod
    def normalize(self, entry, payload, received_at):
        """Every new desk quote in one provider payload, oldest first."""

    @abstractmethod
    def cadence_seconds(self, entry):
        """Seconds until a polled symbol is due again."""

    @abstractmethod
    def classifier(self, entry):
        """Freshness fields stored and published with the symbol's quotes."""

    @abstractmethod
    def strategy(self):
        """The polling plan shown on the providers page."""

    @abstractmethod
    def poll_round(self, entries):
        """Spend the available budget on due symbols and schedule the next round."""

    @abstractmethod
    def market_states(self, symbols):
        """Counts of open, closed and unknown markets."""

    def bars(self, entry, interval_seconds, count):
        """The last `count` closed provider bars, oldest first; (bars, error, http_status)."""
        raise NotImplementedError(f"{self.provider} serves no bars")

    def market_open(self, entry):
        """True or False when the provider says whether the symbol's market is open, else None."""
        return None

    def capabilities(self):
        return {"ticks": self.ticks, "bar_intervals": list(self.bar_intervals)}

    def entries(self):
        return quote_board.entries_for(self.provider)

    def active_symbols(self):
        return sorted(entry.symbol for entry in self.entries())

    def poll_due(self):
        if self.runtime.cooldown_seconds_left() > 0:
            return QUOTE_FEED_RECHECK_SECONDS
        entries = self.entries()
        self.poll_round(entries)
        self.schedule.keep_only(entries)
        return QUOTE_FEED_RECHECK_SECONDS

    def poll(self, entries):
        """Fetches, stores and publishes quotes; returns ({symbol: tick} or None, error)."""
        return self.runtime.guarded(
            partial(self._fetch_and_store, entries), "quote_unavailable", log_level="warning",
            symbols=[entry.symbol for entry in entries],
        )

    def _fetch_and_store(self, entries):
        payloads = self.fetch(entries)
        received_at = utcnow()
        ticks, errors = {}, {}
        for entry in entries:
            try:
                quotes = self.normalize(entry, payloads.get(entry.symbol), received_at)
                ticks[entry.symbol] = quote_board.store_and_publish(quotes, self.classifier(entry))
            except ProviderDataError as error:
                errors[entry.symbol] = error.detail
            except (ArithmeticError, TypeError, ValueError) as error:
                errors[entry.symbol] = f"invalid provider quote: {type(error).__name__}"
        if not ticks:
            raise ProviderDataError(self.provider, "; ".join(errors.values()))
        for symbol, detail in errors.items():
            log.warning("quote_unavailable", provider=self.provider, symbol=symbol, detail=detail)
        self.runtime.record_success()
        return ticks

    def _request(self, call, event, **context):
        """One budgeted provider call outside the poll round; returns its payload or None."""
        payload, _, _ = self.runtime.call(call, event, log_level="warning", **context)
        if payload is not None:
            self.runtime.record_success()
        return payload

    def refresh_symbol(self, symbol):
        """Polls one symbol now; returns (tick, error, http_status)."""
        disabled = self.runtime.disabled()
        if disabled is not None:
            return None, disabled, 503
        entry = quote_board.active_entry(symbol)
        if entry is None:
            quote_board.reload()
            entry = quote_board.active_entry(symbol)
        if entry is None:
            return None, "symbol is not in the active set", 404
        if not entry.serves(self.provider):
            return None, f"{self.provider} is not watching {symbol}", 422
        ticks, error, status = self.runtime.budgeted_call(partial(self.poll, [entry]))
        if ticks is None:
            return None, error, status
        self.schedule.defer(symbol, self.cadence_seconds(entry))
        return ticks[symbol], None, 200

    def runtime_snapshot(self):
        symbols = self.active_symbols()
        return {
            **self.runtime.snapshot(symbols),
            "market_states": self.market_states(symbols),
            "strategy": self.strategy(),
        }

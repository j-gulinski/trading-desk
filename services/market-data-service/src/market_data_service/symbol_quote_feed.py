import time
from abc import ABC, abstractmethod

from desk_runtime.functions import utcnow
from desk_runtime.lifecycle import stopping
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
    """Polls one provider for every watchlist, open-trade and benchmark symbol it serves."""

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

    def before_round(self, entries):
        pass

    def market_states(self, symbols):
        return {"open": 0, "closed": 0, "unknown": len(symbols)}

    def entries(self):
        return quote_board.entries_for(self.provider)

    def active_symbols(self):
        return sorted(entry.symbol for entry in self.entries())

    def poll_due(self):
        """The poll job: polls the served symbols that are due; returns seconds until it looks again."""
        # paused by a cooldown: poll nothing
        if self.runtime.cooldown_seconds_left() > 0:
            return QUOTE_FEED_RECHECK_SECONDS
        # symbols served now: watchlist + open trades + benchmark
        entries = self.entries()
        self.before_round(entries)
        # poll due symbols while the budget allows; the rest stay due
        self.poll_round(entries)
        self.schedule.keep_only(entries)
        return QUOTE_FEED_RECHECK_SECONDS

    def poll_round(self, entries):
        for entry in self.schedule.due_entries(entries):
            if stopping():
                break
            polled, _, _ = self.runtime.budgeted_call(lambda: self._poll_and_defer(entry))
            if polled is None:  # refused: cooldown or budget
                break

    def _poll_and_defer(self, entry):
        """Polls one symbol and schedules its next poll, also after a failed poll;
        returns (entry, error)."""
        _, error = self.poll([entry])
        self.schedule.defer(entry.symbol, self.cadence_seconds(entry))
        return entry, error

    def poll(self, entries):
        """Fetches, stores and publishes quotes; returns ({symbol: tick} or None, error)."""
        return self.runtime.guarded(
            lambda: self._fetch_and_store(entries), "quote_unavailable", log_level="warning",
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
        ticks, error, status = self.runtime.budgeted_call(lambda: self.poll([entry]))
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

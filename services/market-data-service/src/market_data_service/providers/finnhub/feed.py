import time
from functools import partial

from desk_domain.providers import FINNHUB
from desk_runtime.lifecycle import stopping
from desk_runtime.logging_config import get_logger

from market_data_service.config import (
    FINNHUB_MARKET_STATUS_REFRESH_SECONDS,
    FINNHUB_PROVIDER_CLOCK_LAG_SECONDS,
    FRESHNESS_THRESHOLD_MULTIPLIER,
    settings,
)
from market_data_service.provider_runtime import ProviderRuntime
from market_data_service.providers.finnhub.client import FinnhubClient
from market_data_service.providers.finnhub.normalizer import (
    normalize_quote,
    normalize_search_results,
)
from market_data_service.symbol_quote_feed import SymbolQuoteFeed

log = get_logger(settings.runtime.service_name)


def _tier_seconds(entry):
    if entry.tier == 1:
        return settings.finnhub_tier1_poll_seconds
    return settings.finnhub_tier2_poll_seconds


class FinnhubFeed(SymbolQuoteFeed):
    """US equity quotes on tier cadences, slowed down while the US market is closed."""

    def __init__(self, *args):
        super().__init__(*args)
        self._status_checked_at = None

    def fetch(self, entries):
        return {entry.symbol: self.client.quote(entry.symbol) for entry in entries}

    def normalize(self, entry, payload, received_at):
        return [normalize_quote(entry.symbol, entry.asset_class, entry.currency, payload, received_at)]

    def poll_round(self, entries):
        self._refresh_market_status()
        for entry in self.schedule.due_entries(entries):
            if stopping():
                break
            polled, _, _ = self.runtime.budgeted_call(partial(self._poll_and_defer, entry))
            if polled is None:  # refused: cooldown or budget
                break

    def _poll_and_defer(self, entry):
        # Defer even a failed request so one symbol cannot monopolise the budget.
        _, error = self.poll([entry])
        self.schedule.defer(entry.symbol, self.cadence_seconds(entry))
        return entry, error

    def _refresh_market_status(self):
        now = time.monotonic()
        if (
            self._status_checked_at is not None
            and now - self._status_checked_at < FINNHUB_MARKET_STATUS_REFRESH_SECONDS
        ):
            return
        self._status_checked_at = now
        payload = self._request(self.client.market_status, "market_status_failed")
        if payload is None:
            return
        is_open, session = bool(payload.get("isOpen")), payload.get("session")
        self.runtime.set_market_status(is_open, session)
        log.info("market_status", provider=FINNHUB, is_open=is_open, session=session)

    def market_open(self, entry):
        return self.runtime.market_open()

    def cadence_seconds(self, entry):
        if self.runtime.market_open() is False:
            return settings.finnhub_closed_poll_seconds
        return _tier_seconds(entry)

    def classifier(self, entry):
        return {
            "stale_after_seconds": FRESHNESS_THRESHOLD_MULTIPLIER * _tier_seconds(entry)
            + FINNHUB_PROVIDER_CLOCK_LAG_SECONDS,
            "closed_stale_after_seconds":
                FRESHNESS_THRESHOLD_MULTIPLIER * settings.finnhub_closed_poll_seconds,
            "market_open": self.runtime.market_open(),
        }

    def search(self, query):
        payload = self._request(
            partial(self.client.search, query), "symbol_search_unavailable", query=query,
        )
        return None if payload is None else normalize_search_results(payload)

    def market_states(self, symbols):
        is_open = self.runtime.market_open()
        return {
            "open": len(symbols) if is_open is True else 0,
            "closed": len(symbols) if is_open is False else 0,
            "unknown": len(symbols) if is_open is None else 0,
        }

    def strategy(self):
        closed = self.runtime.market_open() is False
        if closed:
            description = (
                f"market closed — confirmation poll every {settings.finnhub_closed_poll_seconds} s "
                f"({settings.finnhub_tier1_poll_seconds} s / {settings.finnhub_tier2_poll_seconds} s when open)"
            )
        else:
            description = (
                f"every {settings.finnhub_tier1_poll_seconds} s tier 1 (open trades + benchmark) · "
                f"every {settings.finnhub_tier2_poll_seconds} s watchlist"
            )
        return {
            "mode": "TIERED",
            "tier1_seconds": settings.finnhub_tier1_poll_seconds,
            "tier2_seconds": settings.finnhub_tier2_poll_seconds,
            "closed_seconds": settings.finnhub_closed_poll_seconds,
            "current_cadence_seconds": settings.finnhub_closed_poll_seconds if closed
            else settings.finnhub_tier1_poll_seconds,
            "description": description,
        }


feed = FinnhubFeed(
    FINNHUB,
    ProviderRuntime(
        FINNHUB,
        bool(settings.finnhub_api_key),
        per_minute=settings.finnhub_budget_per_minute,
        provider_minute_limit=settings.finnhub_provider_limit_per_minute,
    ),
    FinnhubClient(settings.finnhub_api_key),
)

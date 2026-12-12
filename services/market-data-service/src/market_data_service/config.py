import math
import os
from dataclasses import dataclass, field

from desk_runtime.config import EnvReader, RuntimeSettings, read_runtime_settings

FINNHUB_MARKET_STATUS_REFRESH_SECONDS = 600
FINNHUB_PROVIDER_CLOCK_LAG_SECONDS = 60

NBP_GOLD_SYMBOL = "XAUPLN_G"

EIOPA_TIMEOUT_SECONDS = 60
EIOPA_CURVE_REFETCH_SECONDS = 24 * 3600

# Shared HTTP, reconciliation, freshness and failure policy.
REQUEST_TIMEOUT_SECONDS = 10
ACTIVE_SET_REFRESH_SECONDS = 15
RETENTION_SWEEP_INTERVAL_SECONDS = 24 * 3600
FRESHNESS_THRESHOLD_MULTIPLIER = 3
RATE_LIMIT_DEFAULT_COOLDOWN_SECONDS = 60
AUTH_FAILURE_COOLDOWN_SECONDS = 300
TRANSIENT_ERROR_BACKOFF_SECONDS = 10
SYMBOL_SEARCH_CACHE_SECONDS = 600
SYMBOL_SEARCH_RESULT_LIMIT = 10
# A quote history range read reaches back at most this many minutes and returns at most this
# many rows; one Twelve Data time_series request covers it.
QUOTE_HISTORY_RANGE_LIMIT = 5000
QUOTE_HISTORY_DEFAULT_LIMIT = 60
QUOTE_HISTORY_MAX_LIMIT = 200

# Poll jobs. A symbol feed looks at its schedule every second: symbols join the served set and
# manual refreshes push due times back from other threads.
QUOTE_FEED_RECHECK_SECONDS = 1
FAILED_JOB_RETRY_SECONDS = 5

# Background writers: board rows and snapshots are written at least this often after a tick,
# provider request counts and provider audits after a request.
QUOTE_WRITER_FLUSH_SECONDS = 0.25
PROVIDER_WRITER_FLUSH_SECONDS = 1.0

# OfficialFixingFeed polling (NBP, ECB). The job looks every 15 s: a manual refresh from another
# thread pushes the next round back.
OFFICIAL_FIXING_FEED_INTERVAL_SECONDS = 3600
OFFICIAL_FIXING_FEED_RECHECK_SECONDS = 15

# CurveFeed defaults.
CURVE_FEED_RECHECK_SECONDS = 15
CURVE_RETRY_SECONDS = 900


@dataclass(frozen=True)
class Settings:
    runtime: RuntimeSettings

    # Cross-provider budget policy.
    provider_budget_usage_percent: int
    provider_active_window_hours: int

    # Finnhub: US equity quotes and market status.
    finnhub_api_key: str | None = field(repr=False)
    finnhub_tier1_poll_seconds: int
    finnhub_tier2_poll_seconds: int
    finnhub_closed_poll_seconds: int
    finnhub_provider_limit_per_minute: int

    # Twelve Data: equity/FX/commodity quotes and catalog search.
    twelve_data_api_key: str | None = field(repr=False)
    twelve_data_poll_seconds: int
    twelve_data_provider_limit_per_day: int
    twelve_data_provider_limit_per_minute: int

    # NBP and ECB: official reference fixings.
    nbp_fixing_symbols: tuple
    ecb_fixing_symbols: tuple

    # FRED: authenticated time-series source.
    fred_api_key: str | None = field(repr=False)
    fred_provider_limit_per_minute: int

    # EIOPA: public monthly workbook source.
    eiopa_request_budget_per_minute: int

    # Local storage, watchlist bounds and curve refresh.
    snapshot_retention_days: int
    max_active_symbols: int
    curve_refetch_seconds: int

    def _safe_budget(self, provider_limit):
        return max(1, math.floor(provider_limit * self.provider_budget_usage_percent / 100))

    @property
    def finnhub_budget_per_minute(self):
        return self._safe_budget(self.finnhub_provider_limit_per_minute)

    @property
    def twelve_data_daily_budget(self):
        return self._safe_budget(self.twelve_data_provider_limit_per_day)

    @property
    def twelve_data_budget_per_minute(self):
        return self._safe_budget(self.twelve_data_provider_limit_per_minute)

    @property
    def fred_budget_per_minute(self):
        return self._safe_budget(self.fred_provider_limit_per_minute)

    @property
    def provider_active_window_seconds(self):
        return self.provider_active_window_hours * 3600


def _symbol_list(env, name, default):
    return tuple(
        symbol.strip().upper()
        for symbol in env.text(name, default).split(",")
        if symbol.strip()
    )


def load_settings(environ=os.environ):
    env = EnvReader(environ)

    def positive(name, default):
        return env.integer(name, default, minimum=1)

    loaded = Settings(
        runtime=read_runtime_settings(env, "market-data-service", 8001),
        provider_budget_usage_percent=env.integer(
            "PROVIDER_BUDGET_USAGE_PERCENT", 90, minimum=1, maximum=100
        ),
        provider_active_window_hours=env.integer(
            "PROVIDER_ACTIVE_WINDOW_HOURS", 12, minimum=1, maximum=24
        ),
        finnhub_api_key=env.text("FINNHUB_API_KEY"),
        finnhub_tier1_poll_seconds=positive("FINNHUB_TIER1_POLL_SECONDS", 15),
        finnhub_tier2_poll_seconds=positive("FINNHUB_TIER2_POLL_SECONDS", 60),
        finnhub_closed_poll_seconds=positive("FINNHUB_CLOSED_POLL_SECONDS", 300),
        finnhub_provider_limit_per_minute=positive("FINNHUB_PROVIDER_LIMIT_PER_MINUTE", 60),
        twelve_data_api_key=env.text("TWELVE_DATA_API_KEY"),
        # 0 leaves pacing to the daily budget alone.
        twelve_data_poll_seconds=env.integer("TWELVE_DATA_POLL_SECONDS", 900, minimum=0),
        twelve_data_provider_limit_per_day=positive("TWELVE_DATA_PROVIDER_LIMIT_PER_DAY", 800),
        twelve_data_provider_limit_per_minute=positive(
            "TWELVE_DATA_PROVIDER_LIMIT_PER_MINUTE", 8
        ),
        nbp_fixing_symbols=_symbol_list(env, "NBP_FIXING_SYMBOLS", "EURPLN,USDPLN,XAUPLN_G"),
        ecb_fixing_symbols=_symbol_list(env, "ECB_FIXING_SYMBOLS", "EURUSD,EURPLN"),
        fred_api_key=env.text("FRED_API_KEY"),
        fred_provider_limit_per_minute=positive("FRED_PROVIDER_LIMIT_PER_MINUTE", 120),
        eiopa_request_budget_per_minute=positive("EIOPA_REQUEST_BUDGET_PER_MINUTE", 10),
        snapshot_retention_days=env.integer("SNAPSHOT_RETENTION_DAYS", 90, minimum=0),
        max_active_symbols=env.integer("MAX_ACTIVE_SYMBOLS", 25, minimum=0),
        curve_refetch_seconds=env.integer("CURVE_REFETCH_SECONDS", 6 * 3600, minimum=0),
    )
    env.finish()
    return loaded


settings = load_settings()

"""Every wired provider feed, and requests routed to the feed that serves them."""

from functools import partial

from desk_domain.providers import PROVIDERS
from desk_runtime.config import market_defaults
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger
from market_data_service import provider_ledger
from market_data_service.config import settings
from market_data_service.provider_runtime import DISABLED_REASON
from market_data_service.providers.ecb.feed import curve_feed as ecb_curves
from market_data_service.providers.ecb.feed import fixing_feed as ecb_fixings
from market_data_service.providers.eiopa.feed import curve_feed as eiopa
from market_data_service.providers.finnhub.feed import feed as finnhub
from market_data_service.providers.fred.feed import curve_feed as fred
from market_data_service.providers.nbp.feed import feed as nbp
from market_data_service.providers.twelve_data.feed import feed as twelve_data
from market_data_service.scheduler import run_jobs

log = get_logger(settings.runtime.service_name)

SYMBOL_FEEDS = (finnhub, twelve_data)
QUOTE_FEEDS = {feed.provider: feed for feed in (*SYMBOL_FEEDS, nbp, ecb_fixings)}
CURVE_FEEDS = {feed.provider: feed for feed in (ecb_curves, fred, eiopa)}

WATCHLIST_PROVIDERS = tuple(feed.provider for feed in SYMBOL_FEEDS)
WIRED_PROVIDERS = frozenset((*QUOTE_FEEDS, *CURVE_FEEDS))
# one runtime per provider: ECB's fixing and curve feeds share theirs
RUNTIMES = {feed.provider: feed.runtime for feed in (*QUOTE_FEEDS.values(), *CURVE_FEEDS.values())}


def seed_ledgers():
    """Starts each provider's counts for today from the stored ledger; runs at startup before
    the poll threads."""
    now = utcnow()
    stored = provider_ledger.stored_usage(now.date())
    for provider, runtime in RUNTIMES.items():
        requests, credits = stored.get(provider, (0, 0))
        runtime.seed_usage(provider_ledger.DailyUsage(provider, now.date(), requests, credits, now))


def poll_loops():
    """One poll thread per enabled provider, by thread name, running the poll jobs of all its
    feeds (quotes or fixings before curves); logs each disabled provider once."""
    jobs, disabled = {}, set()
    for feed in (*QUOTE_FEEDS.values(), *CURVE_FEEDS.values()):
        if feed.runtime.enabled:
            jobs.setdefault(feed.provider, []).append(feed.poll_due)
        else:
            disabled.add(feed.provider)
    for name in sorted(disabled):
        log.warning("provider_disabled", provider=name, reason=DISABLED_REASON)
    return {f"feed-{name}": partial(run_jobs, name, provider_jobs)
            for name, provider_jobs in jobs.items()}


def runtime_snapshot(provider):
    quote_feed, curve_feed = QUOTE_FEEDS.get(provider), CURVE_FEEDS.get(provider)
    if quote_feed is None:
        return curve_feed.runtime_snapshot()
    snapshot = quote_feed.runtime_snapshot()
    if curve_feed is None:
        return snapshot
    return {
        **snapshot,
        "curves": curve_feed.curve_names(),
        "curve_strategy": curve_feed.strategy(),
        "feeds": {"fixings": snapshot, "curves": curve_feed.runtime_snapshot()},
    }


def providers_overview():
    return [
        {
            "provider": name,
            "group": spec["group"],
            "quotes": spec["quotes"],
            "serves_curves": spec["serves_curves"],
            "runtime": runtime_snapshot(name),
        }
        for name, spec in PROVIDERS.items()
    ]


def refresh_symbol(symbol, provider=None):
    """Returns (tick, error, http_status)."""
    selected = provider or market_defaults().default_quote_provider
    feed = QUOTE_FEEDS.get(selected)
    if feed is None:
        if selected in CURVE_FEEDS:
            return None, f"{selected} serves curves, not quotes", 422
        return None, f"unknown or unwired provider: {provider}", 404
    return feed.refresh_symbol(symbol)

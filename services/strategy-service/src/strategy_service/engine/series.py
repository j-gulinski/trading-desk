"""Bars for one (provider, symbol, interval) key, shared by every strategy on that key."""

import itertools
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime

from desk_domain.freshness import FreshnessState, classify

from strategy_service.market.bars import (
    QUOTES, Bar, BarBuilder, Freshness, MarketEvent, ProviderBar, Quote, Rejection,
)

LOADING = "LOADING"
LIVE = "LIVE"
STALE = "STALE"
STALE_DATA = "STALE_DATA"

# stream observations a loading series holds until its history is in
WAITING_LIMIT = 5000

_series_ids = itertools.count(1)


@dataclass(frozen=True)
class SeriesKey:
    provider: str
    symbol: str
    interval_seconds: int


def data_status(loading: bool, freshness: Freshness | None, now: datetime) -> tuple[str, bool]:
    """The series' status and whether its market is closed.

    LOADING while history loads. Otherwise the ticket's freshness rule on the pair's latest
    stream event: STALE when it is stale or missing, else LIVE, also while the market is closed.
    """
    if loading:
        return LOADING, False
    if freshness is None:
        return STALE, False
    state = classify(freshness.provider_timestamp, freshness.received_at, now,
                     freshness.stale_after_seconds, freshness.market_open,
                     freshness.closed_stale_after_seconds, freshness.grade)
    if state in (FreshnessState.STALE, FreshnessState.MISSING):
        return STALE, False
    return LIVE, state == FreshnessState.CLOSED


def last_received_at(series: "BarSeries", freshness: Freshness | None) -> datetime | None:
    """When the pair's last data was received: by this series or with the pair's freshness."""
    received = [t for t in (series.last_received_at, freshness and freshness.received_at) if t is not None]
    return max(received, default=None)


class BarSeries:
    """Closed bars kept for warm-up and the open bar; its status comes from its pair's
    freshness, which the runner keeps.

    `kind` is BARS when the provider sends closed bars and QUOTES when bars are built from ticks.
    """

    def __init__(self, key: SeriesKey, kind: str, max_bars: int):
        self.key = key
        self.kind = kind
        # Tells a history result for this series from one for an earlier series on the same key.
        self.series_id = next(_series_ids)
        self.builder = BarBuilder(key.interval_seconds)
        self.bars: deque[Bar] = deque(maxlen=max_bars)
        self.last_data_time: datetime | None = None
        self.last_received_at: datetime | None = None
        self.rejected: Counter[Rejection] = Counter()
        self.reported: Counter[Rejection] = Counter()
        self.last_error: str | None = None
        # a load is on its way: stream observations wait, strategies created meanwhile too
        self.loading = False
        self.waiting: deque = deque(maxlen=WAITING_LIMIT)
        # a refresh after the next provider bar's close is scheduled
        self.refresh_due = False
        # its STALE status was published to its strategies
        self.stale_published = False
        self.strategy_ids: list[str] = []

    def renew_id(self):
        """Results requested under the previous id are dropped from now on."""
        self.series_id = next(_series_ids)

    def streamed(self, event: MarketEvent) -> bool:
        """True when the event carries this series' data, not only its pair's freshness."""
        if self.kind == QUOTES:
            return isinstance(event.observation, Quote)
        return event.interval_seconds == self.key.interval_seconds

    def stream_fed(self) -> bool:
        """True when the stream brings this series' bars, so history only fills a break."""
        return self.kind == QUOTES or self.key.interval_seconds == 60

    def observe(self, freshness: Freshness):
        if freshness.received_at is not None:
            self.last_received_at = freshness.received_at

    def holds(self, observation: Quote | ProviderBar) -> bool:
        """True when the series has taken this observation or a later one already."""
        last = self.builder.last_timestamp
        time = observation.start_time if isinstance(observation, ProviderBar) else observation.provider_timestamp
        return last is not None and time <= last

    def add(self, observation: Quote | ProviderBar, source: str) -> Bar | Rejection | None:
        result = self.builder.add(observation, source)
        if isinstance(result, Rejection):
            self.rejected[result] += 1
            return result
        if isinstance(observation, ProviderBar):
            self.last_data_time = observation.end_time
        else:
            self.last_data_time = observation.provider_timestamp
        if observation.received_at is not None:
            self.last_received_at = max(self.last_received_at or observation.received_at,
                                        observation.received_at)
        if result is not None:
            self.bars.append(result)
        return result

    def unreported_rejections(self) -> Counter[Rejection]:
        fresh = self.rejected - self.reported
        self.reported = self.rejected.copy()
        return fresh

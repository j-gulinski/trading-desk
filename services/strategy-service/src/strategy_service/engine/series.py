"""Bars for one (provider, symbol, interval) key, shared by every strategy on that key."""

import itertools
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime

from strategy_service.market.bars import Bar, BarBuilder, ProviderBar, Quote, Rejection

CATCHING_UP = "CATCHING_UP"
HISTORY_LOADED = "HISTORY"

_series_ids = itertools.count(1)


@dataclass(frozen=True)
class SeriesKey:
    provider: str
    symbol: str
    interval_seconds: int


class BarSeries:
    """Closed bars kept for warm-up, the open bar and the series' data status.

    `kind` is BARS when the provider sends closed bars and QUOTES when bars are built from ticks.
    """

    def __init__(self, key: SeriesKey, kind: str, max_bars: int):
        self.key = key
        self.kind = kind
        # Tells a history result for this series from one for an earlier series on the same key.
        self.series_id = next(_series_ids)
        self.builder = BarBuilder(key.interval_seconds)
        self.bars: deque[Bar] = deque(maxlen=max_bars)
        self.freshness = CATCHING_UP
        self.market_freshness: str | None = None
        self.last_data_time: datetime | None = None
        self.last_received_at: datetime | None = None
        self.accepted = 0
        self.rejected: Counter[Rejection] = Counter()
        self.last_error: str | None = None
        # an immediate load is on its way; strategies created meanwhile wait for it
        self.loading = False
        # a refresh after the next provider bar's close is scheduled
        self.refresh_due = False
        self.strategy_ids: list[str] = []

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
        self.accepted += 1
        if isinstance(observation, ProviderBar):
            self.last_data_time = observation.end_time
        else:
            self.last_data_time = observation.provider_timestamp
        self.last_received_at = observation.received_at
        if result is not None:
            self.bars.append(result)
        return result

"""Messages to the runner thread, the only owner of bar series and strategies."""

from concurrent.futures import Future
from dataclasses import dataclass

from strategy_service.engine.series import SeriesKey
from strategy_service.market.bars import ProviderBar, Quote
from strategy_service.strategies import Strategy


@dataclass(frozen=True)
class Create:
    strategy: Strategy
    strategy_type: str
    params: dict
    key: SeriesKey
    kind: str
    asset_class: str
    reply: Future


@dataclass(frozen=True)
class Delete:
    strategy_id: str
    reply: Future


@dataclass(frozen=True)
class HistoryLoaded:
    key: SeriesKey
    series_id: int
    observations: list[Quote | ProviderBar]
    freshness: str | None
    refresh: bool = False


@dataclass(frozen=True)
class HistoryFailed:
    key: SeriesKey
    series_id: int
    attempt: int
    error: str
    refresh: bool = False

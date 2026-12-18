"""Messages to the runner thread, the only owner of bar series and strategies."""

from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from strategy_service.engine.series import SeriesKey
from strategy_service.market.bars import Freshness, MarketEvent, ProviderBar, Quote
from strategy_service.strategies import Strategy


@dataclass(frozen=True)
class Create:
    """A stored strategy to run: new from HTTP, at start with the anchor it warmed up from, or
    with new params under the id of a running strategy, which it replaces."""

    strategy_id: str
    strategy: Strategy
    strategy_type: str
    params: dict
    key: SeriesKey
    kind: str
    asset_class: str
    created_at: datetime
    execution_mode: str
    book_id: str | None
    quantity: Decimal | None
    anchor_bar_time: datetime | None = None
    paused: bool = False
    reply: Future | None = None


@dataclass(frozen=True)
class Delete:
    strategy_id: str
    reply: Future


@dataclass(frozen=True)
class ChartRequest:
    """A strategy's chart and positions, built when asked so the runner does not copy them on
    every bar; the reply is False for an unknown strategy."""

    strategy_id: str
    reply: Future


@dataclass(frozen=True)
class SetPaused:
    strategy_id: str
    paused: bool
    reply: Future


@dataclass(frozen=True)
class HistoryLoaded:
    """`stored` are the series' own bars from its oldest anchor, already in the database, when
    the request asked for them; `observations` come from Market Data. t0 and received_at mark
    the response's arrival."""

    key: SeriesKey
    series_id: int
    observations: list[Quote | ProviderBar]
    refresh: bool = False
    stored: list[ProviderBar] = field(default_factory=list)
    t0: float | None = None
    received_at: datetime | None = None


@dataclass(frozen=True)
class HistoryFailed:
    key: SeriesKey
    series_id: int
    attempt: int
    error: str
    refresh: bool = False


@dataclass(frozen=True)
class Observed:
    """A stream event, with its arrival on the monotonic clock (t0) and the wall clock."""

    event: MarketEvent
    t0: float
    received_at: datetime


@dataclass(frozen=True)
class Reconnected:
    """The stream connected: what it carried during a break is missing. `freshness` is each
    pair's state from Market Data's snapshot at connection."""

    freshness: dict[tuple[str, str], Freshness]

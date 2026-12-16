"""A strategy as the runner holds it: the strategy object, its chart and the positions since start."""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from strategy_service.engine.chart import SinceStart, advance
from strategy_service.engine.series import SeriesKey
from strategy_service.market.bars import Bar
from strategy_service.strategies import SignalState, Strategy

PAPER = "PAPER"
LIVE = "LIVE"
EXECUTION_MODES = (PAPER, LIVE)


@dataclass
class RunningStrategy:
    strategy_id: str
    strategy_type: str
    params: dict
    key: SeriesKey
    asset_class: str
    created_at: datetime
    execution_mode: str
    book_id: str | None
    quantity: Decimal | None
    strategy: Strategy
    chart: deque
    since_start: SinceStart
    simulation: dict | None = None
    warmed: bool = False
    sources: set[str] = field(default_factory=set)
    anchor_bar_time: datetime | None = None
    last_signal: dict | None = None
    paused: bool = False

    def apply(self, bar: Bar) -> tuple[SignalState, dict]:
        """The state before this bar and the chart entry the bar produced."""
        previous = self.chart[-1]["state"] if self.chart else SignalState.WAIT
        entry = advance(self.strategy, bar)
        self.sources.add(bar.source)
        self.chart.append(entry)
        self.since_start.add(previous, entry)
        return previous, entry

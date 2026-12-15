"""The runner thread: it alone changes bar series and strategies; others read its snapshot."""

import queue
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

from desk_runtime import lifecycle
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger

from strategy_service.engine.chart import SinceStart, advance, simulate
from strategy_service.engine.messages import Create, Delete, HistoryFailed, HistoryLoaded
from strategy_service.engine.series import CATCHING_UP, HISTORY_LOADED, BarSeries, SeriesKey
from strategy_service.market.bars import BARS, HISTORY, STREAM, Bar
from strategy_service.strategies import SignalState, Strategy

log = get_logger("strategy-service")

# A series of provider bars this long or longer asks Market Data for its next bar after it
# should have closed; one-minute bars come with the stream instead. The grace covers the
# provider publishing a bar up to 45 s after it ends.
REFRESHED_MIN_INTERVAL_SECONDS = 300
REFRESH_GRACE_SECONDS = 60
REFRESH_MAX_WAIT_SECONDS = 3600


@dataclass
class RunningStrategy:
    strategy_id: str
    strategy_type: str
    params: dict
    key: SeriesKey
    asset_class: str
    created_at: datetime
    strategy: Strategy
    chart: deque
    since_start: SinceStart
    simulation: dict | None = None
    warmed: bool = False
    sources: set[str] = field(default_factory=set)

    def apply(self, bar: Bar):
        previous = self.chart[-1]["state"] if self.chart else SignalState.WAIT
        entry = advance(self.strategy, bar)
        self.sources.add(bar.source)
        self.chart.append(entry)
        self.since_start.add(previous, entry)


@dataclass(frozen=True)
class StrategyView:
    """What Bottle reads: built by the runner, never changed afterwards."""

    state: dict
    bars: tuple
    open_bar: dict | None
    simulation: dict | None
    since_start: dict
    last_received_at: datetime | None


class Runner:
    def __init__(self, inbox: queue.Queue, warmup_bars: int, request_history, clock=utcnow):
        self.inbox = inbox
        self.warmup_bars = warmup_bars
        self.request_history = request_history
        self.clock = clock
        self.series: dict[SeriesKey, BarSeries] = {}
        self.strategies: dict[str, RunningStrategy] = {}
        self.snapshot: dict[str, StrategyView] = {}

    def send(self, message):
        self.inbox.put(message)

    def run(self):
        while not lifecycle.stopping():
            try:
                message = self.inbox.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self.process(message)
            except Exception as error:
                log.exception("runner_message_failed", message=type(message).__name__)
                reply = getattr(message, "reply", None)
                if reply is not None and not reply.done():
                    reply.set_exception(error)

    def process(self, message):
        match message:
            case Create():
                self._create(message)
            case Delete():
                self._delete(message)
            case HistoryLoaded():
                self._history_loaded(message)
            case HistoryFailed():
                self._history_failed(message)
            case _:
                raise TypeError(f"unknown runner message: {type(message).__name__}")

    def _create(self, message: Create):
        """Adds the strategy and asks for the newest history: a new series loads its window, an
        existing one adds the bars closed since its last load. The strategy warms up when the
        history arrives, on the series' bars as of then."""
        series = self.series.get(message.key)
        if series is None:
            series = BarSeries(message.key, message.kind, self.warmup_bars)
            self.series[message.key] = series
        if not series.loading:
            series.loading = True
            self.request_history(message.key, series.series_id, series.kind, 0)
        created_at = self.clock()
        running = RunningStrategy(
            strategy_id=str(uuid.uuid4()),
            strategy_type=message.strategy_type,
            params=message.params,
            key=message.key,
            asset_class=message.asset_class,
            created_at=created_at,
            strategy=message.strategy,
            chart=deque(maxlen=self.warmup_bars),
            since_start=SinceStart(created_at, self.warmup_bars),
        )
        self.strategies[running.strategy_id] = running
        series.strategy_ids.append(running.strategy_id)
        self._publish(series)
        message.reply.set_result(running.strategy_id)

    def _delete(self, message: Delete):
        running = self.strategies.pop(message.strategy_id, None)
        if running is None:
            message.reply.set_result(False)
            return
        series = self.series[running.key]
        series.strategy_ids.remove(running.strategy_id)
        if not series.strategy_ids:
            del self.series[running.key]
        snapshot = dict(self.snapshot)
        del snapshot[running.strategy_id]
        self.snapshot = snapshot
        message.reply.set_result(True)

    def _history_loaded(self, message: HistoryLoaded):
        """Adds the observations newer than the series holds; a top-up returns the older ones too."""
        series = self._current(message.key, message.series_id)
        if series is None:
            return
        rejected = series.rejected.copy()
        closed = 0
        for observation in message.observations:
            if series.holds(observation):
                continue
            bar = series.add(observation, HISTORY)
            if isinstance(bar, Bar):
                closed += 1
                for strategy_id in series.strategy_ids:
                    running = self.strategies[strategy_id]
                    if running.warmed:
                        running.apply(bar)
        for strategy_id in series.strategy_ids:
            running = self.strategies[strategy_id]
            if not running.warmed:
                self._warm_up(running, series)
        series.freshness = HISTORY_LOADED
        series.market_freshness = message.freshness
        series.last_error = None
        if message.refresh:
            series.refresh_due = False
        else:
            series.loading = False
        self._plan_refresh(series)
        log.info(
            "history_loaded",
            provider=series.key.provider,
            symbol=series.key.symbol,
            interval_seconds=series.key.interval_seconds,
            observations=len(message.observations),
            closed_bars=closed,
            kept_bars=len(series.bars),
            freshness=message.freshness,
            rejected={reason.value: count for reason, count in (series.rejected - rejected).items()},
        )
        self._publish(series)

    def _history_failed(self, message: HistoryFailed):
        series = self._current(message.key, message.series_id)
        if series is None:
            return
        series.last_error = message.error
        log.warning(
            "history_failed",
            provider=series.key.provider,
            symbol=series.key.symbol,
            attempt=message.attempt,
            error=message.error,
        )
        waiting = any(not self.strategies[sid].warmed for sid in series.strategy_ids)
        if not message.refresh and not waiting:
            series.loading = False
        if waiting or message.refresh:
            self.request_history(
                message.key, message.series_id, series.kind, message.attempt + 1, refresh=message.refresh,
            )
        self._publish(series)

    def _plan_refresh(self, series: BarSeries):
        """Asks again after the next provider bar should have closed, counted from the newest
        bar's own end: the provider's grid, not one computed here."""
        if (series.refresh_due or series.kind != BARS or not series.bars
                or series.key.interval_seconds < REFRESHED_MIN_INTERVAL_SECONDS):
            return
        interval = series.key.interval_seconds
        since_start = (self.clock() - series.bars[-1].bar_time).total_seconds()
        # the first bar end on the newest bar's grid that is still ahead
        next_close = (since_start // interval + 1) * interval
        wait = min(next_close - since_start + REFRESH_GRACE_SECONDS, REFRESH_MAX_WAIT_SECONDS)
        series.refresh_due = True
        self.request_history(series.key, series.series_id, series.kind, 0, refresh=True, delay_seconds=wait)

    def _current(self, key: SeriesKey, series_id: int) -> BarSeries | None:
        series = self.series.get(key)
        return series if series is not None and series.series_id == series_id else None

    def _warm_up(self, running: RunningStrategy, series: BarSeries):
        """Brings a strategy to the series' current bars, as if it had run alongside them, and
        keeps the result on the bars closed before it started as its historical simulation."""
        for bar in series.bars:
            running.apply(bar)
        running.simulation = simulate(
            [entry for entry in running.chart if entry["end_time"] <= running.created_at],
        )
        running.warmed = True

    def _publish(self, series: BarSeries):
        snapshot = dict(self.snapshot)
        for strategy_id in series.strategy_ids:
            snapshot[strategy_id] = self._view(self.strategies[strategy_id], series)
        self.snapshot = snapshot

    def _view(self, running: RunningStrategy, series: BarSeries) -> StrategyView:
        strategy = running.strategy
        last_bar = running.chart[-1] if running.chart else None
        open_bar = series.builder.open_bar
        state = {
            "strategy_id": running.strategy_id,
            "type": running.strategy_type,
            "params": running.params,
            "symbol": running.key.symbol,
            "market_data_provider": running.key.provider,
            "asset_class": running.asset_class,
            "bar_interval_seconds": running.key.interval_seconds,
            "data_kind": series.kind,
            "created_at": running.created_at,
            "status": "ACTIVE",
            "state": strategy.state,
            "position": running.since_start.position,
            "reason": strategy.reason,
            "warmup": {
                "required_bars": strategy.required_bars,
                "bars_seen": strategy.bars_seen,
                "ready": strategy.state != SignalState.WAIT,
                "source": "+".join(s for s in (HISTORY, STREAM) if s in running.sources) or None,
            },
            "indicators": dict(strategy.indicators),
            "last_bar_time": last_bar["bar_time"] if last_bar else None,
            "last_price": last_bar["close"] if last_bar else None,
            "data_status": series.freshness if running.warmed else CATCHING_UP,
            "data_freshness": series.market_freshness,
            "last_error": series.last_error,
            "last_data_time": series.last_data_time,
            "last_data_received_at": series.last_received_at,
        }
        return StrategyView(
            state=state,
            bars=tuple(running.chart),
            open_bar=None if open_bar is None else {
                "bar_time": open_bar.bar_time,
                "end_time": open_bar.end_time,
                "open": open_bar.open,
                "high": open_bar.high,
                "low": open_bar.low,
                "close": open_bar.close,
                "quotes": open_bar.quotes,
                "source": open_bar.source,
                "complete": False,
            },
            simulation=running.simulation,
            since_start=running.since_start.view(),
            last_received_at=series.last_received_at,
        )

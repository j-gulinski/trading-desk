"""The runner thread: it alone changes bar series and strategies; others read its snapshot.

Nothing here waits for I/O: history is requested from the loader, records go to the writer's
queue, orders to the order worker's queue, and state views are swapped in memory. A chart is
built only when HTTP asks for it. Logging in the loop
stays at DEBUG.
"""

import queue
import time
from collections import deque

from desk_runtime import lifecycle
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger

from strategy_service.engine.chart import SinceStart, simulate
from strategy_service.engine.messages import (
    ChartRequest, Create, Delete, HistoryFailed, HistoryLoaded, Observed, Reconnected, SetPaused,
)
from strategy_service.engine.metrics import Metrics
from strategy_service.engine.publisher import Publisher, signal_event, stale_event
from strategy_service.engine.running import LIVE, RunningStrategy
from strategy_service.engine.series import (
    STALE, BarSeries, SeriesKey, data_status, last_received_at,
)
from strategy_service.engine.view import StrategyView, chart_view, strategy_view
from strategy_service.market.bars import (
    BARS, HISTORY, STREAM, Bar, Freshness, Rejection, closed_bar,
)
from strategy_service.strategies import SignalState

log = get_logger("strategy-service")

# A series of provider bars this long or longer asks Market Data for its next bar after it
# should have closed; one-minute bars come with the stream instead. The grace covers the
# provider publishing a bar up to 45 s after it ends.
REFRESHED_MIN_INTERVAL_SECONDS = 300
REFRESH_GRACE_SECONDS = 60
REFRESH_MAX_WAIT_SECONDS = 3600


class Runner:
    """`records` puts bars, signals, anchors and audits on the writer and tells how many still
    wait; `orders` hands LIVE strategies' orders to the order worker and tells whether it took
    them; `request_history` asks the history loader. `monotonic` is the clock t0 comes from."""

    def __init__(self, inbox: queue.Queue, warmup_bars: int, request_history, records, orders,
                 backlog_threshold: int, publisher: Publisher, metrics: Metrics, clock=utcnow,
                 monotonic=time.monotonic):
        self.inbox = inbox
        self.warmup_bars = warmup_bars
        self.request_history = request_history
        self.records = records
        self.orders = orders
        self.backlog_threshold = backlog_threshold
        self.publisher = publisher
        self.metrics = metrics
        self.clock = clock
        self.monotonic = monotonic
        self.series: dict[SeriesKey, BarSeries] = {}
        self.freshness: dict[tuple[str, str], Freshness] = {}
        self.strategies: dict[str, RunningStrategy] = {}
        self.snapshot: dict[str, StrategyView] = {}
        self.backlogged = False

    def send(self, message):
        self.inbox.put(message)

    def run(self):
        next_check = self.monotonic() + 1
        while not lifecycle.stopping():
            try:
                message = self.inbox.get(timeout=max(0.0, next_check - self.monotonic()))
            except queue.Empty:
                message = None
            if message is not None:
                try:
                    self.process(message)
                except Exception as error:
                    log.exception("runner_message_failed", message=type(message).__name__)
                    reply = getattr(message, "reply", None)
                    if reply is not None and not reply.done():
                        reply.set_exception(error)
            if self.monotonic() >= next_check:
                self.check()
                next_check = self.monotonic() + 1

    def process(self, message):
        match message:
            case Observed():
                self._observed(message)
            case Create():
                self._create(message)
            case Delete():
                self._delete(message)
            case SetPaused():
                self._set_paused(message)
            case ChartRequest():
                self._chart(message)
            case HistoryLoaded():
                self._history_loaded(message)
            case HistoryFailed():
                self._history_failed(message)
            case Reconnected():
                self._reconnected(message)
            case _:
                raise TypeError(f"unknown runner message: {type(message).__name__}")

    def check(self):
        """Once a second: a series turning STALE on its pair's freshness facts holds its
        strategies at WAIT, a loading series keeps what was published before, rejected
        observations and the writer's backlog become audits. Repeated quotes on a closed market
        are counted without an audit."""
        for series in self.series.values():
            freshness = self._freshness(series)
            stale = self._stale(series)
            if stale and freshness is not None and not series.stale_published:
                self._hold_stale(series)
            if not series.loading:
                series.stale_published = stale and freshness is not None
            rejected = series.unreported_rejections()
            closed_repeats = (set(rejected) == {Rejection.DUPLICATE}
                              and freshness is not None and freshness.market_open is False)
            if rejected and not closed_repeats:
                key = series.key
                self.records.audit(
                    "QUOTE_REJECTED", "Observations rejected by the bar builder",
                    severity="WARNING" if Rejection.INVALID_PRICE in rejected else "INFO",
                    payload={"provider": key.provider, "symbol": key.symbol,
                             "interval_seconds": key.interval_seconds,
                             "rejected": {reason.value: count for reason, count in rejected.items()}},
                )
        pending = self.records.pending()
        if pending > self.backlog_threshold and not self.backlogged:
            self.records.audit(
                "PERSISTENCE_QUEUE_BACKLOG", "Records waiting for the database passed the threshold",
                severity="WARNING", payload={"pending": pending, "threshold": self.backlog_threshold},
            )
        self.backlogged = pending > self.backlog_threshold

    def _hold_stale(self, series: BarSeries):
        """Each warmed, active strategy with a bar publishes WAIT on its last bar; nothing is
        stored as a signal and no order is handed."""
        received_at = last_received_at(series, self._freshness(series))
        t0 = self.monotonic()
        for strategy_id in series.strategy_ids:
            running = self.strategies[strategy_id]
            if not running.warmed or running.paused or not running.chart:
                continue
            event = self.publisher.publish(stale_event(running, running.chart[-1], received_at), t0)
            running.last_signal = event
            self.records.audit(
                "SIGNAL_SUPPRESSED", f"{event['previous_state']} held at WAIT: data is stale",
                entity_id=running.strategy_id, severity="WARNING",
                payload={"previous_state": event["previous_state"], "state": event["state"],
                         "reason": event["reason"], "bar_time": event["bar_time"],
                         "signal_id": event["signal_id"]},
            )
        self._publish(series)

    def _create(self, message: Create):
        """Adds the strategy, or replaces the running one with the same id. A replacement with an
        anchor replays from it: the series takes a new id, so results requested before are
        dropped, and loads its stored bars. On a live stream-fed series a strategy without an
        anchor warms up at once on the series' bars; otherwise it waits for a load, which a
        series not loading yet requests."""
        series = self.series.get(message.key)
        if series is None:
            series = BarSeries(message.key, message.kind, self.warmup_bars)
            self.series[message.key] = series
        running = RunningStrategy(
            strategy_id=message.strategy_id,
            strategy_type=message.strategy_type,
            params=message.params,
            key=message.key,
            asset_class=message.asset_class,
            created_at=message.created_at,
            execution_mode=message.execution_mode,
            book_id=message.book_id,
            quantity=message.quantity,
            strategy=message.strategy,
            chart=deque(maxlen=self.warmup_bars),
            since_start=SinceStart(message.created_at, self.warmup_bars),
            anchor_bar_time=message.anchor_bar_time,
            paused=message.paused,
        )
        replacing = running.strategy_id in self.strategies
        if not replacing:
            series.strategy_ids.append(running.strategy_id)
        self.strategies[running.strategy_id] = running
        if replacing and running.anchor_bar_time is not None:
            series.renew_id()
            series.refresh_due = False
            self._load(series)
        elif series.loading:
            pass
        elif (series.stream_fed() and series.builder.last_timestamp is not None
                and running.anchor_bar_time is None):
            self._finish_warm_up(running, series)
        else:
            self._load(series)
        self._publish(series)
        if message.reply is not None:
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

    def _set_paused(self, message: SetPaused):
        running = self.strategies.get(message.strategy_id)
        if running is None:
            message.reply.set_result(False)
            return
        running.paused = message.paused
        self._publish(self.series[running.key])
        message.reply.set_result(True)

    def _chart(self, message: ChartRequest):
        running = self.strategies.get(message.strategy_id)
        message.reply.set_result(
            False if running is None else chart_view(running, self.series[running.key]))

    def _observed(self, message: Observed):
        event = message.event
        self.metrics.observations += 1
        self.freshness[(event.provider, event.symbol)] = event.freshness
        for series in self.series.values():
            if series.key.provider != event.provider or series.key.symbol != event.symbol:
                continue
            series.observe(event.freshness)
            if series.streamed(event):
                if series.loading:
                    series.waiting.append(message)
                else:
                    self._take(series, message, streamed=True)
            self._publish(series)

    def _take(self, series: BarSeries, message: Observed, streamed: bool):
        bar = series.add(message.event.observation, STREAM)
        if isinstance(bar, Rejection):
            self.metrics.rejected += 1
        elif isinstance(bar, Bar):
            self._closed(series, bar, message.t0, message.received_at, streamed)

    def _reconnected(self, message: Reconnected):
        """Takes the pairs' state at connection unless an event brought a newer one, then
        stream-fed series load what the stream carried while it was away."""
        for pair, freshness in message.freshness.items():
            held = self.freshness.get(pair)
            if held is None or _newer(freshness, held):
                self.freshness[pair] = freshness
        for series in self.series.values():
            if series.stream_fed() and not series.loading:
                self._load(series)
            self._publish(series)

    def _load(self, series: BarSeries, attempt: int = 0):
        """Stored bars are read for a series that holds none yet and for a strategy that replays
        from its anchor."""
        series.loading = True
        last = series.builder.last_timestamp
        replaying = any(not self.strategies[strategy_id].warmed
                        and self.strategies[strategy_id].anchor_bar_time is not None
                        for strategy_id in series.strategy_ids)
        self.request_history(series.key, series.series_id, series.kind, attempt,
                             stored_bars=last is None or replaying, after=last)

    def _history_loaded(self, message: HistoryLoaded):
        """Adds the stored bars, then Market Data's observations newer than the series holds,
        then the stream observations that waited for them. Strategies waiting for warm-up take
        the bars from their anchor quietly: stored bars the series already holds, then the
        series' bars newer than their own last bar. Warmed strategies take new bars as usual."""
        series = self._current(message.key, message.series_id)
        if series is None:
            return
        t0 = self.monotonic() if message.t0 is None else message.t0
        for stored in message.stored:
            if not series.holds(stored):
                bar = series.add(stored, HISTORY)
                if isinstance(bar, Bar):
                    self._replay(series, bar)
            else:
                self._replay_warming(series, closed_bar(stored, HISTORY))
        for bar in list(series.bars):
            self._replay_warming(series, bar)
        for observation in message.observations:
            if not series.holds(observation):
                bar = series.add(observation, HISTORY)
                if isinstance(bar, Bar):
                    self._closed(series, bar, t0, message.received_at, streamed=False)
        for strategy_id in series.strategy_ids:
            running = self.strategies[strategy_id]
            if not running.warmed:
                self._finish_warm_up(running, series)
        series.last_error = None
        if message.refresh:
            series.refresh_due = False
        else:
            self._take_waiting(series)
        self._plan_refresh(series)
        log.debug("history_loaded", provider=series.key.provider, symbol=series.key.symbol,
                  interval_seconds=series.key.interval_seconds, stored=len(message.stored),
                  observations=len(message.observations), kept_bars=len(series.bars))
        self._publish(series)

    def _history_failed(self, message: HistoryFailed):
        series = self._current(message.key, message.series_id)
        if series is None:
            return
        series.last_error = message.error
        log.debug("history_failed", provider=series.key.provider, symbol=series.key.symbol,
                  attempt=message.attempt, error=message.error)
        if message.refresh:
            self.request_history(series.key, series.series_id, series.kind, message.attempt + 1,
                                 refresh=True)
        elif all(self.strategies[strategy_id].warmed for strategy_id in series.strategy_ids):
            log.debug("history_gap_kept", provider=series.key.provider, symbol=series.key.symbol)
            self._take_waiting(series)
        else:
            self._load(series, message.attempt + 1)
        self._publish(series)

    def _take_waiting(self, series: BarSeries):
        series.loading = False
        waiting = list(series.waiting)
        series.waiting.clear()
        for observed in waiting:
            self._take(series, observed, streamed=False)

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
        self.request_history(series.key, series.series_id, series.kind, 0, refresh=True,
                             delay_seconds=wait)

    def _freshness(self, series: BarSeries) -> Freshness | None:
        return self.freshness.get((series.key.provider, series.key.symbol))

    def _stale(self, series: BarSeries) -> bool:
        return data_status(series.loading, self._freshness(series), self.clock())[0] == STALE

    def _current(self, key: SeriesKey, series_id: int) -> BarSeries | None:
        series = self.series.get(key)
        return series if series is not None and series.series_id == series_id else None

    def _closed(self, series: BarSeries, bar: Bar, t0: float, received_at, streamed: bool):
        """A bar that entered the series: given to every strategy, then a signal for each warmed
        strategy that is not paused and whose state changed, and for a LIVE strategy an order
        when it turns LONG or leaves LONG for FLAT. While the series is STALE a change is only
        audited as suppressed. t0 and received_at mark the arrival of the observation that closed
        the bar. The bar is stored whatever its path."""
        self.metrics.bars += 1
        changes = self._replay(series, bar)
        t1 = self.monotonic()
        stale = self._stale(series)
        for running, previous in changes:
            if running.paused:
                continue
            if stale:
                entry = running.chart[-1]
                self.records.audit(
                    "SIGNAL_SUPPRESSED", f"{previous} -> {entry['state']} held back: data is stale",
                    entity_id=running.strategy_id, severity="WARNING",
                    payload={"previous_state": str(previous), "state": str(entry["state"]),
                             "reason": entry["reason"], "bar_time": entry["bar_time"]},
                )
                continue
            event = self.publisher.publish(signal_event(running, previous, running.chart[-1], received_at), t0)
            running.last_signal = event
            self.metrics.signal(event["latency_us"], round((t1 - t0) * 1_000_000), streamed)
            ordered = self._order(running, event)
            self.records.signal(event, ordered)
            self.records.audit(
                "SIGNAL_STATE_CHANGED", f"{previous} -> {event['state']}",
                entity_id=running.strategy_id,
                payload={"signal_id": event["signal_id"], "bar_time": event["bar_time"],
                         "previous_state": event["previous_state"], "state": event["state"],
                         "reason": event["reason"]},
            )
        key = series.key
        self.records.bar(key.provider, key.symbol, key.interval_seconds, bar)

    def _order(self, running: RunningStrategy, event: dict) -> bool:
        """Hands the signal's order to the order worker; False when there is none or it was
        dropped."""
        if running.execution_mode != LIVE:
            return False
        if event["state"] == SignalState.LONG:
            return self.orders.open(
                strategy_id=running.strategy_id, signal_id=event["signal_id"],
                client_seen_price=event["price"], book_id=running.book_id,
                asset_class=running.asset_class, symbol=running.key.symbol,
                provider=running.key.provider, quantity=running.quantity,
            )
        if event["previous_state"] == SignalState.LONG and event["state"] == SignalState.FLAT:
            return self.orders.close(strategy_id=running.strategy_id, signal_id=event["signal_id"],
                                     client_seen_price=event["price"])
        return False

    def _replay(self, series: BarSeries, bar: Bar) -> list[tuple[RunningStrategy, str]]:
        """Warmed strategies take the bar and return their state changes; strategies still
        warming up take it quietly from their anchor."""
        changes = []
        for strategy_id in series.strategy_ids:
            running = self.strategies[strategy_id]
            if running.warmed:
                if running.anchor_bar_time is None:
                    self._anchor(running, bar.bar_time)
                previous, entry = running.apply(bar)
                if bar.end_time <= running.created_at:
                    running.simulation = _simulation(running)
                if entry["state"] != previous:
                    changes.append((running, previous))
            elif _from_anchor(running, bar):
                self._apply_quietly(running, bar)
        return changes

    def _replay_warming(self, series: BarSeries, bar: Bar):
        """A bar the series already holds, for the strategies replaying from their anchor."""
        for strategy_id in series.strategy_ids:
            running = self.strategies[strategy_id]
            if not running.warmed and _from_anchor(running, bar):
                self._apply_quietly(running, bar)

    def _apply_quietly(self, running: RunningStrategy, bar: Bar):
        """A warm-up bar. The historical simulation covers the bars before the start, so it is
        taken when the replay passes the start, before a long replay pushes them off the chart."""
        if running.simulation is None and bar.end_time > running.created_at:
            running.simulation = _simulation(running)
        running.apply(bar)

    def _finish_warm_up(self, running: RunningStrategy, series: BarSeries):
        """A strategy that replayed from its anchor is warm. A new one, or one whose anchor
        brought no bars, warms up on the series' bars as if it had run alongside them. The first
        bar it counts, here or later, becomes the anchor a restart replays it from."""
        replayed = bool(running.chart)
        if not replayed:
            if running.anchor_bar_time is not None:
                log.debug("anchor_without_bars", strategy_id=running.strategy_id)
            for bar in series.bars:
                self._apply_quietly(running, bar)
            if series.bars:
                self._anchor(running, series.bars[0].bar_time)
        if running.simulation is None:
            running.simulation = _simulation(running)
        running.warmed = True
        self.records.audit(
            "WARMUP_COMPLETED", "Strategy warmed up", entity_id=running.strategy_id,
            payload={"bars": running.strategy.bars_seen,
                     "source": "STORED_BARS_FROM_ANCHOR" if replayed else "SERIES_BARS"},
        )

    def _anchor(self, running: RunningStrategy, bar_time):
        running.anchor_bar_time = bar_time
        self.records.anchor(running.strategy_id, bar_time)

    def _publish(self, series: BarSeries):
        snapshot = dict(self.snapshot)
        freshness = self._freshness(series)
        for strategy_id in series.strategy_ids:
            snapshot[strategy_id] = strategy_view(self.strategies[strategy_id], series, freshness)
        self.snapshot = snapshot


def _newer(freshness: Freshness, held: Freshness) -> bool:
    if freshness.received_at is None or held.received_at is None:
        return held.received_at is None
    return freshness.received_at > held.received_at


def _from_anchor(running: RunningStrategy, bar: Bar) -> bool:
    """True when the bar is at or after the anchor and newer than the strategy's last bar."""
    return (running.anchor_bar_time is not None and bar.bar_time >= running.anchor_bar_time
            and (not running.chart or bar.bar_time > running.chart[-1]["bar_time"]))


def _simulation(running: RunningStrategy) -> dict:
    return simulate([entry for entry in running.chart if entry["end_time"] <= running.created_at])

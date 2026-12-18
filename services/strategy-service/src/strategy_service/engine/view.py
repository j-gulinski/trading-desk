"""What HTTP threads read about a strategy: the state, refreshed by the runner after each
observation, and the chart, built only when asked. Neither changes after it is built."""

from dataclasses import dataclass
from datetime import datetime

from strategy_service.engine.running import RunningStrategy
from strategy_service.engine.series import BarSeries, last_received_at
from strategy_service.market.bars import HISTORY, STREAM, Freshness
from strategy_service.strategies import SignalState


@dataclass(frozen=True)
class StrategyView:
    """The data status depends on the time of reading, so readers compute it from `loading`
    and `freshness` with series.data_status."""

    state: dict
    loading: bool
    freshness: Freshness | None
    last_received_at: datetime | None
    last_signal: dict | None
    paused: bool


@dataclass(frozen=True)
class ChartView:
    bars: tuple
    open_bar: dict | None
    simulation: dict | None
    since_start: dict


def strategy_view(running: RunningStrategy, series: BarSeries, freshness: Freshness | None) -> StrategyView:
    strategy = running.strategy
    last_bar = running.chart[-1] if running.chart else None
    received_at = last_received_at(series, freshness)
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
        "execution_mode": running.execution_mode,
        "book_id": running.book_id,
        "quantity": running.quantity,
        "state": strategy.state,
        "position": running.since_start.position,
        "position_since": _position_since(running),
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
        "last_error": series.last_error,
        "last_data_time": series.last_data_time,
        "last_data_received_at": received_at,
    }
    return StrategyView(
        state=state,
        loading=series.loading,
        freshness=freshness,
        last_received_at=received_at,
        last_signal=running.last_signal,
        paused=running.paused,
    )


def chart_view(running: RunningStrategy, series: BarSeries) -> ChartView:
    open_bar = series.builder.open_bar
    return ChartView(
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
    )


def _position_since(running: RunningStrategy) -> datetime | None:
    """The bar the current position began on: the open position's entry, else the last exit,
    else the first bar the chart holds."""
    if not running.chart:
        return None
    since_start = running.since_start
    if since_start.open is not None:
        return since_start.open["entry_time"]
    if since_start.positions:
        return since_start.positions[-1]["exit_time"]
    return running.chart[0]["bar_time"]

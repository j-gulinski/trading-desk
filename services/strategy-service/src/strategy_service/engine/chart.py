"""A strategy's chart entries, its historical simulation and the positions it took since start."""

import math
from collections import deque
from datetime import datetime

from strategy_service.engine.series import SeriesKey
from strategy_service.market.bars import HISTORY, BarBuilder, Bar, ProviderBar, Quote
from strategy_service.strategies import SignalState, Strategy

CLOSED = "CLOSED"
UNFINISHED = "UNFINISHED"
OPEN = "OPEN"


def advance(strategy: Strategy, bar: Bar) -> dict:
    """Feeds one closed bar to the strategy and returns the chart entry it produced."""
    state = strategy.update(bar.close)
    return {
        "bar_time": bar.bar_time,
        "end_time": bar.end_time,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "quotes": bar.quotes,
        "source": bar.source,
        "complete": True,
        "indicators": dict(strategy.indicators),
        "state": state,
        "reason": strategy.reason,
    }


def replay_history(strategy: Strategy, key: SeriesKey, observations: list[Quote | ProviderBar],
                   max_bars: int) -> list[dict]:
    """The entries a new strategy would have after warming up on these observations."""
    builder = BarBuilder(key.interval_seconds)
    bars = deque(maxlen=max_bars)
    for observation in observations:
        bar = builder.add(observation, HISTORY)
        if isinstance(bar, Bar):
            bars.append(bar)
    return [advance(strategy, bar) for bar in bars]


def simulate(entries) -> dict:
    """Each LONG period bought at the close of its first LONG bar and sold at the close of the
    first bar after it. A period still LONG at the last entry is UNFINISHED: marked at the last
    close and left out of the hit rate. No costs or slippage."""
    signals = []
    current = None
    for entry in entries:
        if entry["state"] == SignalState.LONG and current is None:
            current = _period(entry, UNFINISHED)
            signals.append(current)
        elif current is not None:
            _hold(current, entry)
            if entry["state"] != SignalState.LONG:
                _close(current, entry)
                current = None
    ready = [entry for entry in entries if entry["state"] != SignalState.WAIT]
    first, last = (ready[0]["close"], ready[-1]["close"]) if ready else (None, None)
    return {
        "signals": signals,
        "summary": {
            "bars": len(ready),
            "from": ready[0]["bar_time"] if ready else None,
            "to": ready[-1]["bar_time"] if ready else None,
            "long_bars": sum(1 for entry in ready if entry["state"] == SignalState.LONG),
            **_results(signals, first, last),
        },
    }


class SinceStart:
    """Positions the strategy took after it started.

    A position opens when the signal changes to LONG on a bar that closed after the start and
    closes when the signal leaves LONG. A LONG signal carried over from history opens nothing: the
    strategy waits for the next change, as it would after a restart.
    """

    def __init__(self, started_at: datetime, max_positions: int):
        self.started_at = started_at
        self.positions: deque[dict] = deque(maxlen=max_positions)
        self.open: dict | None = None
        self.start_close: float | None = None
        self.last_close: float | None = None
        self.bars = 0

    def add(self, previous_state: str, entry: dict):
        if entry["end_time"] <= self.started_at:
            self.start_close = entry["close"]
            return
        self.bars += 1
        self.last_close = entry["close"]
        if self.open is None:
            if entry["state"] == SignalState.LONG and previous_state != SignalState.LONG:
                self.open = _period(entry, OPEN)
                self.positions.append(self.open)
            return
        _hold(self.open, entry)
        if entry["state"] != SignalState.LONG:
            _close(self.open, entry)
            self.open = None

    @property
    def position(self) -> str:
        return SignalState.LONG if self.open is not None else SignalState.FLAT

    def view(self) -> dict:
        positions = [dict(position) for position in self.positions]
        return {
            "started_at": self.started_at,
            "positions": positions,
            "summary": {"bars": self.bars, **_results(positions, self.start_close, self.last_close)},
        }


def _period(entry, status):
    return {
        "entry_time": entry["bar_time"],
        "entry_price": entry["close"],
        "entry_reason": entry.get("reason"),
        "exit_time": None,
        "exit_price": None,
        "exit_reason": None,
        "bars": 0,
        "return": 0.0,
        "status": status,
    }


def _hold(period, entry):
    period["bars"] += 1
    period["return"] = entry["close"] / period["entry_price"] - 1


def _close(period, entry):
    period.update(
        exit_time=entry["bar_time"],
        exit_price=entry["close"],
        exit_reason=entry.get("reason"),
        status=CLOSED,
    )


def _results(periods, first_close, last_close) -> dict:
    closed = [period for period in periods if period["status"] == CLOSED]
    wins = sum(1 for period in closed if period["return"] > 0)
    return {
        "signals": len(periods),
        "closed": len(closed),
        "wins": wins,
        "hit_rate": wins / len(closed) if closed else None,
        "strategy_return": math.prod(1 + period["return"] for period in periods) - 1,
        "buy_and_hold_return": (
            last_close / first_close - 1 if first_close and last_close is not None else None
        ),
    }

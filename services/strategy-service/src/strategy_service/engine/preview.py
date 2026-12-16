"""A strategy's result on the latest history, computed in the request thread.

It runs the warm-up code on a new strategy and series that the runner never sees, so a preview
cannot change a running strategy.
"""

from datetime import timedelta

from strategy_service.engine.chart import replay_history, simulate
from strategy_service.engine.history_loader import HISTORY_WINDOW_MINUTES
from strategy_service.engine.series import SeriesKey
from strategy_service.market.bars import BARS
from strategy_service.market.history import fetch_bars, fetch_quotes
from strategy_service.strategies import SignalState, Strategy

# A preview accepts provider bars one bar behind, so editing parameters reuses the stored bars.
PREVIEW_MAX_MISSING_BARS = 1


def preview(strategy: Strategy, key: SeriesKey, kind: str, market_data_url: str, max_bars: int,
            now) -> dict:
    """The preview body without asset class; raises MarketDataUnavailable."""
    if kind == BARS:
        observations = fetch_bars(
            market_data_url, key.provider, key.symbol, key.interval_seconds, max_bars,
            PREVIEW_MAX_MISSING_BARS,
        )
    else:
        since = now - timedelta(minutes=HISTORY_WINDOW_MINUTES)
        observations = fetch_quotes(market_data_url, key.provider, key.symbol, since)
    entries = replay_history(strategy, key, observations, max_bars)
    return {
        "data_kind": kind,
        "state": strategy.state,
        "reason": strategy.reason,
        "warmup": {
            "required_bars": strategy.required_bars,
            "bars_seen": strategy.bars_seen,
            "ready": strategy.state != SignalState.WAIT,
        },
        "bars": entries,
        "historical_simulation": simulate(entries),
    }

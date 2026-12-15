"""The service's runner and history loader, sharing the runner's inbox."""

import queue

from strategy_service.config import settings
from strategy_service.engine.history_loader import HistoryLoader
from strategy_service.engine.runner import Runner
from strategy_service.market.bars import BARS
from strategy_service.market.history import fetch_bars, fetch_quotes


def fetch_series(key, kind, since):
    """A series' history: the newest provider bars, or the stored quotes since `since`."""
    if kind == BARS:
        return fetch_bars(
            settings.market_data_url, key.provider, key.symbol, key.interval_seconds,
            settings.warmup_bars, 0,
        )
    return fetch_quotes(settings.market_data_url, key.provider, key.symbol, since), None


inbox = queue.Queue()
loader = HistoryLoader(fetch_series, inbox.put)
runner = Runner(inbox, settings.warmup_bars, loader.request)

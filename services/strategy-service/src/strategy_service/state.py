"""Assembles the service: the runner and its inbox, the history loader, the stream client, the
order worker and the writer. Stored strategies that are not deleted are queued for the runner
before any thread starts."""

import queue
from dataclasses import dataclass
from functools import partial

from desk_runtime.background_writer import BackgroundWriter
from desk_runtime.logging_config import get_logger
from desk_runtime.streams import EventHub

from strategy_service.config import Settings
from strategy_service.engine.execution import OrderWorker
from strategy_service.engine.history_loader import HistoryLoader
from strategy_service.engine.messages import Create, Observed, Reconnected
from strategy_service.engine.metrics import Metrics
from strategy_service.engine.publisher import Publisher
from strategy_service.engine.runner import Runner
from strategy_service.engine.series import SeriesKey
from strategy_service.market.bars import BARS
from strategy_service.market.history import fetch_bars, fetch_quotes, pair_freshness
from strategy_service.market.stream_client import StreamClient
from strategy_service.persistence import records
from strategy_service.persistence.strategies import (
    active_strategies, read_open_order, write_open_order,
)
from strategy_service.strategies import create_strategy
from strategy_service.trading import trade_action


@dataclass(frozen=True)
class Service:
    runner: Runner
    hub: EventHub
    loader: HistoryLoader
    stream: StreamClient
    orders: OrderWorker
    writer: BackgroundWriter


def build_service(settings: Settings) -> Service:
    log = get_logger(settings.runtime.service_name)
    inbox = queue.Queue()
    writer = BackgroundWriter("strategy-writer", records.write)
    record_queue = records.RecordQueue(writer, settings.runtime.service_name)
    loader = HistoryLoader(
        partial(fetch_series, settings),
        lambda key: records.stored_bars(key.provider, key.symbol, key.interval_seconds),
        inbox.put,
    )
    hub = EventHub(log)
    orders = OrderWorker(
        partial(trade_action.send_order, settings.trade_action_url),
        partial(trade_action.order_status, settings.trade_action_url),
        read_open_order, write_open_order, record_queue.audit,
        unavailable=trade_action.TradeActionUnavailable, refused=trade_action.OrderRefused,
    )
    runner = Runner(
        inbox, settings.warmup_bars, loader.request, record_queue, orders,
        settings.persistence_backlog_threshold, Publisher(hub), Metrics(settings.metrics_window),
    )
    stream = StreamClient(
        settings.market_data_stream_url,
        partial(pair_freshness, settings.market_data_url),
        lambda event, t0, received_at: inbox.put(Observed(event, t0, received_at)),
        lambda freshness: inbox.put(Reconnected(freshness)),
        record_queue.audit,
        log,
    )
    for message in restored_strategies(log):
        inbox.put(message)
    return Service(runner, hub, loader, stream, orders, writer)


def restored_strategies(log) -> list[Create]:
    """A Create for each stored strategy that is not deleted, with the anchor it warmed up from
    and whether it is paused."""
    restored = []
    for stored in active_strategies():
        try:
            strategy = create_strategy(stored.strategy_type, stored.params)
        except ValueError as error:
            log.error("strategy_not_restored", strategy_id=stored.strategy_id, error=str(error))
            continue
        if stored.anchor_bar_time is None:
            log.warning("strategy_anchor_missing", strategy_id=stored.strategy_id)
        restored.append(Create(
            stored.strategy_id, strategy, stored.strategy_type, stored.params,
            SeriesKey(stored.provider, stored.symbol, stored.interval_seconds), stored.data_kind,
            stored.asset_class, stored.created_at, stored.execution_mode, stored.book_id,
            stored.quantity, stored.anchor_bar_time, stored.paused,
        ))
    log.info("strategies_restored", strategies=len(restored))
    return restored


def fetch_series(settings: Settings, key, kind, since):
    """A series' newest history: provider bars, or the stored quotes since `since`."""
    if kind == BARS:
        return fetch_bars(
            settings.market_data_url, key.provider, key.symbol, key.interval_seconds,
            settings.warmup_bars, 0,
        )
    return fetch_quotes(settings.market_data_url, key.provider, key.symbol, since)

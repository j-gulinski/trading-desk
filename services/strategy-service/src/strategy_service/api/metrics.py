from desk_runtime.background_writer import BackgroundWriter
from desk_runtime.metrics import percentiles

from strategy_service.engine.execution import OrderWorker
from strategy_service.engine.runner import Runner
from strategy_service.market.stream_client import StreamClient


def signal_metrics(runner: Runner, stream: StreamClient, writer: BackgroundWriter,
                   orders: OrderWorker) -> dict:
    """The `signals` section of /metrics: the runner's counters since start and percentiles over
    the last `window` signals from the stream."""
    metrics = runner.metrics
    latency_us = metrics.latency_us.copy()
    strategy_update_us = metrics.strategy_update_us.copy()
    return {
        "observations_received": metrics.observations,
        "observations_rejected": metrics.rejected,
        "bars_closed": metrics.bars,
        "signals_emitted": metrics.signals,
        "strategies_active": sum(not view.paused for view in runner.snapshot.values()),
        "latency_us": percentiles(latency_us),
        "strategy_update_us": percentiles(strategy_update_us),
        "window": latency_us.maxlen,
        "samples": len(latency_us),
        "persistence_queue_depth": writer.stats()["depth"],
        "order_queue_depth": orders.stats()["depth"],
        "stream": stream.health()["market_data_stream"],
    }

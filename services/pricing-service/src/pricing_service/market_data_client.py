"""Checkpointed Market Data SSE consumer and targeted valuation dispatcher."""

import json
import threading
import urllib.request

from desk_runtime.config import market_defaults
from desk_runtime.lifecycle import add_readiness_check
from desk_runtime.logging_config import get_logger
from desk_runtime.streams import follow_stream
from pricing_service.state import state
from pricing_service.config import settings
from pricing_service.book_risk import sample_and_publish
from pricing_service.valuation_engine import audit, value_trades

log = get_logger(settings.runtime.service_name)
stream_ready = threading.Event()
add_readiness_check("market_data_stream", stream_ready.is_set)


def _handle(event_type, tick):
    state.record_market_event(tick.get("event_time"))

    if event_type == "market_remove":
        state.drop_spots(tick.get("rows") or [])
        return

    if event_type == "curve_tick":
        if state.update_curve(tick):
            value_trades(state.trades_for_curve(tick["curve_name"]))
        return

    if not state.update_spot(tick):
        return
    value_trades(state.trades_for_quote(tick["provider"], tick["symbol"]))
    defaults = market_defaults()
    if tick["symbol"] == defaults.benchmark_symbol and tick["provider"] == defaults.benchmark_provider:
        if tick.get("mid") is not None and tick.get("freshness") == "LIVE":
            sample_and_publish(tick["mid"])


def _reconcile_market_state():
    """Replace local state from a snapshot and return its stream checkpoint.

    The caller opens the SSE response first. Events emitted while this request runs
    are therefore queued by Market Data and can be consumed after the snapshot.
    """
    try:
        with urllib.request.urlopen(settings.market_data_snapshot_url, timeout=10) as response:
            snapshot = json.loads(response.read())
        state.replace_market_state(
            snapshot.get("spots") or {}, snapshot.get("curves") or {}
        )
    except Exception as error:
        log.warning("market_state_reconcile_failed", error=str(error))
        raise RuntimeError("market-data snapshot reconciliation failed") from error

    spots = snapshot.get("spots") or {}
    curves = snapshot.get("curves") or {}
    checkpoint = {
        "stream_id": snapshot.get("stream_id"),
        "event_id": snapshot.get("event_id"),
    }
    log.info(
        "market_state_reconciled",
        spots=len(spots),
        curves=len(curves),
        stream_id=checkpoint["stream_id"],
        event_id=checkpoint["event_id"],
    )
    try:
        valuations = value_trades(state.active_trades_snapshot())
        log.info("active_trades_revalued_after_reconcile", valuations=len(valuations))
    except Exception:
        log.exception("reconciled_active_trade_revaluation_failed")
    return checkpoint


def _at_or_before_checkpoint(tick, checkpoint):
    if not checkpoint or tick.get("stream_id") != checkpoint.get("stream_id"):
        return False
    try:
        event_id = int(tick.get("event_id"))
        checkpoint_id = int(checkpoint.get("event_id"))
    except (TypeError, ValueError):
        return False
    return event_id <= checkpoint_id


def _handle_after_checkpoint(event_type, tick, checkpoint):
    if not _at_or_before_checkpoint(tick, checkpoint):
        _handle(event_type, tick)


def _set_connected(connected):
    state.set_market_data_connection("CONNECTED" if connected else "RECONNECTING")
    if connected:
        audit("STREAM_CONNECTED", "Connected to market data stream")
    else:
        audit("STREAM_DISCONNECTED", "Market data stream disconnected", severity="WARNING")


def market_data_stream_consumer():
    follow_stream(settings.market_data_stream_url, _reconcile_market_state, _handle_after_checkpoint,
                  _set_connected, log, stream_ready)

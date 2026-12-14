import json
import threading
import urllib.request

from desk_runtime.config import market_defaults
from desk_runtime.lifecycle import add_readiness_check
from desk_runtime.logging_config import get_logger
from desk_runtime.streams import follow_stream

from pricing_service.book_risk import sample_and_publish
from pricing_service.config import settings
from pricing_service.state import state
from pricing_service.valuation_engine import audit, value_trades

log = get_logger(settings.runtime.service_name)
stream_ready = threading.Event()
add_readiness_check("market_data_stream", stream_ready.is_set)


def _handle(event_type, tick, checkpoint):
    stream_id, event_id = checkpoint
    if tick["stream_id"] == stream_id and tick["event_id"] <= event_id:
        return
    state.record_market_event(tick.get("event_time"))

    if event_type == "market_remove":
        state.drop_spots(tick.get("rows") or [])
        return

    if event_type == "curve_tick":
        if state.update_curve(tick):
            value_trades(state.trades_for(tick["curve_name"]))
        return

    if event_type != "market_tick" or not state.update_spot(tick):
        return
    key = tick["provider"], tick["symbol"]
    value_trades(state.trades_for(key))
    defaults = market_defaults()
    if key == (defaults.benchmark_provider, defaults.benchmark_symbol):
        sample_and_publish(tick)


def _reconcile_market_state():
    # SSE is already open. Ignore only frames covered by this producer's snapshot.
    with urllib.request.urlopen(settings.market_data_snapshot_url, timeout=10) as response:
        snapshot = json.load(response)
    spots, curves = snapshot["spots"], snapshot["curves"]
    state.replace_market_state(spots, curves)
    count = value_trades(state.active_trades_snapshot())
    stream_id, event_id = snapshot["stream_id"], snapshot["event_id"] or 0
    log.info("market_state_reconciled", spots=len(spots), curves=len(curves),
             stream_id=stream_id, event_id=event_id, valuations=count)
    return stream_id, event_id


def _set_connected(connected):
    state.set_market_data_connection("CONNECTED" if connected else "RECONNECTING")
    if connected:
        audit("STREAM_CONNECTED", "Connected to market data stream")
    else:
        audit("STREAM_DISCONNECTED", "Market data stream disconnected", severity="WARNING")


def market_data_stream_consumer():
    follow_stream(settings.market_data_stream_url, _reconcile_market_state, _handle,
                  _set_connected, log, stream_ready)

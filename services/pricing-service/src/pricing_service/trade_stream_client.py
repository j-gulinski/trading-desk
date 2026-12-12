"""Trade event consumer: keeps the active set and terminal valuations in step with the
trade event log of Trade Action."""

import threading

from desk_domain.trade_records import active_trade_from_json
from desk_runtime.streams import follow_stream
from desk_runtime.lifecycle import add_readiness_check
from desk_runtime.logging_config import get_logger
from pricing_service import repository
from pricing_service.state import state
from pricing_service.config import settings
from pricing_service.valuation_engine import clear_blocked, value_trades
from pricing_service.valuation_publisher import publish_valuation

log = get_logger(settings.runtime.service_name)
stream_ready = threading.Event()
add_readiness_check("trade_stream", stream_ready.is_set)


def snapshot():
    offset, active, realized, names, finals = repository.load_snapshot()
    state.replace_trades(active, realized, names)
    for valuation in finals:
        clear_blocked(valuation.trade_id)
        publish_valuation(valuation)
    value_trades(state.active_trades_snapshot())
    state.record_trade_event_id(offset)
    log.info("trade_stream_snapshot", offset=offset, active_trades=len(active), finalized=len(finals))
    return offset


def _trade_opened(data):
    trade = active_trade_from_json(data["trade"])
    state.add_active_trade(trade)
    value_trades([trade])


def _trade_closed(data):
    trade_id = data["trade_id"]
    finals = repository.finalize_close(trade_id)
    state.retire_trade(trade_id, finals)
    clear_blocked(trade_id)
    for valuation in finals:
        publish_valuation(valuation)


def _trades_reassigned(data):
    moved = state.move_trades(data["trade_ids"], data["to_book_id"], data["to_book_name"])
    value_trades(moved)


def _book_updated(data):
    value_trades(state.rename_book(data["book_id"], data["name"]))


def _no_change(data):
    """A rejected order changed no trade."""


_HANDLERS = {
    "trade_opened": _trade_opened,
    "trade_closed": _trade_closed,
    "trades_reassigned": _trades_reassigned,
    "book_updated": _book_updated,
    "trade_action_rejected": _no_change,
}


def _set_connected(connected):
    state.set_trade_stream_connection("CONNECTED" if connected else "RECONNECTING")


def trade_stream_consumer():
    offset = None

    def resume_after():
        nonlocal offset
        if offset is None:
            offset = snapshot()
        return offset

    def handle(event_type, data, _checkpoint):
        nonlocal offset
        event_id = data["event_id"]
        if event_id <= offset:
            return
        try:
            _HANDLERS[event_type](data)
            state.record_trade_event_id(event_id)
        except Exception:
            # Partial application is possible. Rebuild from committed rows before reconnecting.
            offset = None
            raise
        offset = event_id

    follow_stream(settings.trade_stream_url, None, handle, _set_connected, log, stream_ready,
                  resume_after=resume_after)

"""Per-action steps of the order worker. Every function runs inside the worker's transaction
and never commits; the worker appends the outcome's event last and commits."""

from dataclasses import dataclass
from uuid import UUID

from desk_domain.audit import write_audit
from desk_domain.contract_data import trade_instrument
from desk_domain.trade_records import active_trade_record
from desk_domain.trade_rules import validate_quantity, validate_side
from trade_action_service import repository
from trade_action_service.config import settings
from trade_action_service.trade_validation import execution_quote, opening_instrument

REJECTION_LABELS = {"OPEN_TRADE": "Open", "CLOSE_TRADE": "Close", "REASSIGN_TRADES": "Reassign"}
PROCESSING_FAILED = "processing failed"
OPENED_EVENT = "trade_opened"
CLOSED_EVENT = "trade_closed"
REASSIGNED_EVENT = "trades_reassigned"
REJECTED_EVENT = "trade_action_rejected"
# The action each executed outcome event records; a rejection carries its action in the payload.
OUTCOME_ACTIONS = {
    OPENED_EVENT: "OPEN_TRADE",
    CLOSED_EVENT: "CLOSE_TRADE",
    REASSIGNED_EVENT: "REASSIGN_TRADES",
}


@dataclass(frozen=True)
class Outcome:
    """What an order ended with: the event to append (an executed order's payload carries
    the result body the status read returns) and, for a rejection, the reason."""
    event_type: str
    payload: dict
    reason: str | None = None
    trade_id: str | None = None


def _audit(session, event_type, message, intent, severity="INFO", payload=None,
           entity_type="TRADE", entity_id=None):
    write_audit(
        settings.runtime.service_name,
        event_type,
        message,
        entity_type=entity_type,
        entity_id=entity_id or intent.get("trade_id"),
        correlation_id=intent.get("client_request_id"),
        severity=severity,
        payload=payload,
        session=session,
    )


def rejected(session, intent, reason, *, error=None):
    action = intent["action_type"]
    reassign = action == "REASSIGN_TRADES"
    payload = {"reason": reason}
    if error:
        payload["error"] = error
    else:
        payload.update(provider=intent.get("market_data_provider"), symbol=intent.get("symbol"),
                       client_seen_price=intent.get("client_seen_price"))
    label = "failed" if error else "rejected"
    _audit(
        session, "ACTION_FAILED" if error else "ACTION_REJECTED",
        f"{REJECTION_LABELS[action]} {label}: {reason}", intent,
        severity="ERROR" if error else "WARNING", payload=payload,
        entity_type="BOOK" if reassign else "TRADE",
        entity_id=intent["book_id"] if reassign else None,
    )
    return Outcome(REJECTED_EVENT, {
        "action_type": action, "trade_id": intent.get("trade_id"), "reason": reason,
    }, reason=reason, trade_id=intent.get("trade_id"))


def _price_audit(quote, intent, symbol):
    return {
        "provider": quote.provider, "symbol": symbol, "freshness": quote.state.value,
        "client_seen_price": intent.get("client_seen_price"),
        "quote_timestamp": quote.provider_timestamp.isoformat() if quote.provider_timestamp else None,
        "snapshot_id": str(quote.snapshot_id) if quote.snapshot_id else None,
    }


def open_trade(session, order):
    intent = order.payload
    book = repository.lock_active_book(session, UUID(intent["book_id"]))
    if book is None:
        raise ValueError("unknown or inactive book")
    if book.expected_asset_class != intent["asset_class"]:
        raise ValueError(f"{book.name} takes {book.expected_asset_class}, not {intent['asset_class']}")
    instrument, listed = opening_instrument(session, intent)
    side = validate_side(instrument, intent["side"])
    validate_quantity(instrument, intent.get("quantity"))
    quote = execution_quote(session, instrument, intent, intent.get("market_data_provider"), side)
    trade = repository.insert_trade(session, intent, instrument, listed, quote)
    if trade is None:
        raise RuntimeError("trade key already exists without an event")
    _audit(session, "TRADE_CREATED", "Trade created", intent, payload={
        **_price_audit(quote, intent, instrument.symbol),
        "price_basis": quote.basis, "executed_price": str(quote.price),
    })
    return Outcome(OPENED_EVENT, {
        "trade": {**active_trade_record(trade, book.name), "status": trade.status,
                  "opened_at": trade.opened_at},
        "result": {"status": "opened", "trade_id": intent["trade_id"],
                   "client_request_id": order.client_request_id, "executed_price": str(quote.price)},
    }, trade_id=intent["trade_id"])


def close_trade(session, order):
    intent = order.payload
    trade = repository.active_trade(session, UUID(intent["trade_id"]))
    if trade is None:
        raise ValueError("trade is not open")
    instrument = trade_instrument(trade)
    side = "SELL" if trade.side == "BUY" else "BUY"
    quote = execution_quote(session, instrument, intent, trade.market_data_provider, side, closing=True)
    closed = repository.close_trade(session, trade, intent.get("close_reason"), quote)
    if closed is None:
        raise ValueError("trade is not open")
    _audit(session, "TRADE_CLOSED", "Trade closed", intent, payload={
        **_price_audit(quote, intent, instrument.symbol),
        "close_price": str(quote.price), "close_reason": intent.get("close_reason"),
    })
    return Outcome(CLOSED_EVENT, {
        "trade_id": intent["trade_id"], "book_id": str(closed.book_id),
        "close_price": quote.price, "closed_at": closed.closed_at,
        "result": {"status": "closed", "trade_id": intent["trade_id"], "close_price": str(quote.price)},
    }, trade_id=intent["trade_id"])


def reassign_trades(session, order):
    intent = order.payload
    source = repository.get_book(session, UUID(intent["book_id"]))
    target = repository.lock_active_book(session, UUID(intent["target_book_id"]))
    if source is None or target is None or source.book_id == target.book_id:
        raise ValueError("unknown or same book")
    if source.expected_asset_class != target.expected_asset_class:
        raise ValueError("asset class mismatch")
    trade_ids = repository.reassign_active_trades(session, source.book_id, target.book_id)
    for trade_id in trade_ids:
        _audit(session, "TRADE_REASSIGNED", f"Trade moved from {source.name} to {target.name}",
               intent, entity_id=str(trade_id), payload={
                   "from_book_id": str(source.book_id),
                   "to_book_id": str(target.book_id),
               })
    result = {"status": "reassigned", "moved": len(trade_ids), "target_book": target.name}
    return Outcome(REASSIGNED_EVENT, {
        "from_book_id": str(source.book_id), "to_book_id": str(target.book_id),
        "to_book_name": target.name, "trade_ids": [str(trade_id) for trade_id in trade_ids],
        "result": result,
    })


ACTIONS = {
    "OPEN_TRADE": open_trade,
    "CLOSE_TRADE": close_trade,
    "REASSIGN_TRADES": reassign_trades,
}

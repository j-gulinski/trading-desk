"""Per-action steps of the order worker. Every function runs inside the worker's transaction
and never commits; the worker appends the outcome's event last and commits."""

from dataclasses import dataclass

from trade_action_service import repository
from trade_action_service.config import settings
from desk_domain.audit import write_audit
from desk_domain.trade_records import active_trade_record
from desk_runtime.logging_config import get_logger


log = get_logger(settings.runtime.service_name)

REJECTION_LABELS = {"OPEN_TRADE": "Open", "CLOSE_TRADE": "Close", "REASSIGN_TRADES": "Reassign"}
ACTIONS = frozenset(REJECTION_LABELS)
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


def _rejected_event(intent, reason):
    return Outcome(REJECTED_EVENT, {
        "action_type": intent["action_type"], "trade_id": intent.get("trade_id"), "reason": reason,
    }, reason=reason, trade_id=intent.get("trade_id"))


def rejected(session, intent, reason):
    action = intent["action_type"]
    reassign = action == "REASSIGN_TRADES"
    _audit(
        session, "ACTION_REJECTED", f"{REJECTION_LABELS[action]} rejected: {reason}", intent,
        severity="WARNING",
        payload={
            "reason": reason,
            "provider": intent.get("market_data_provider"),
            "symbol": intent.get("symbol"),
            "client_seen_price": intent.get("client_seen_price"),
        },
        entity_type="BOOK" if reassign else "TRADE",
        entity_id=intent.get("book_id") if reassign else None,
    )
    return _rejected_event(intent, reason)


def failed(session, intent, error):
    """The outcome of an order whose processing kept failing; error names the last failure."""
    action = intent["action_type"]
    reassign = action == "REASSIGN_TRADES"
    _audit(
        session, "ACTION_FAILED", f"{REJECTION_LABELS[action]} failed: {PROCESSING_FAILED}", intent,
        severity="ERROR",
        payload={"reason": PROCESSING_FAILED, "error": error},
        entity_type="BOOK" if reassign else "TRADE",
        entity_id=intent.get("book_id") if reassign else None,
    )
    return _rejected_event(intent, PROCESSING_FAILED)


def _opened(session, intent, plan, execution):
    quote, price = plan["quote"], plan["price"]
    _audit(session, "TRADE_CREATED", "Trade created", intent, payload={
        "provider": plan["provider"],
        "symbol": intent.get("symbol"),
        "freshness": quote.state.value,
        "executed_price": str(price),
        "client_seen_price": intent.get("client_seen_price"),
        "price_basis": quote.executed_basis(intent.get("side")),
        "quote_timestamp": (
            quote.provider_timestamp.isoformat()
            if quote.provider_timestamp is not None else None
        ),
        "snapshot_id": str(quote.snapshot_id) if quote.snapshot_id else None,
    })
    # The trade was inserted through Core, so it is read back with its instrument.
    trade = repository.get_trade(session, execution["trade_id"])
    book = repository.get_book(session, trade.book_id)
    result = {"status": "opened", "trade_id": str(trade.trade_id),
              "client_request_id": intent["client_request_id"], "executed_price": str(price)}
    log.info("trade_created", trade_id=str(trade.trade_id), symbol=intent.get("symbol"),
             book_id=intent.get("book_id"), side=intent.get("side"),
             quantity=intent.get("quantity"), provider=plan["provider"],
             executed_price=str(price))
    return Outcome(OPENED_EVENT, {
        "trade": {**active_trade_record(trade, book.name), "status": trade.status,
                  "opened_at": trade.opened_at},
        "result": result,
    }, trade_id=str(trade.trade_id))


def _closed(session, intent, plan, execution):
    trade, quote, price = plan["trade"], plan["quote"], plan["price"]
    _audit(session, "TRADE_CLOSED", "Trade closed", intent, payload={
        "provider": plan["provider"], "symbol": trade.instrument.symbol,
        "freshness": quote.state.value, "close_price": str(price),
        "client_seen_price": intent.get("client_seen_price"),
        "close_reason": intent.get("close_reason"),
        "quote_timestamp": quote.provider_timestamp.isoformat() if quote.provider_timestamp else None,
        "snapshot_id": str(quote.snapshot_id) if quote.snapshot_id else None,
    })
    result = {"status": "closed", "trade_id": intent["trade_id"], "close_price": str(price)}
    log.info("trade_closed", trade_id=intent["trade_id"], provider=plan["provider"],
             close_price=str(price), close_reason=intent.get("close_reason"))
    return Outcome(CLOSED_EVENT, {
        "trade_id": str(trade.trade_id), "book_id": str(execution["book_id"]),
        "close_price": price, "closed_at": execution["closed_at"], "result": result,
    }, trade_id=intent["trade_id"])


def _reassigned(session, intent, plan, execution):
    source, target = plan["source"], plan["target"]
    trade_ids = execution["trade_ids"]
    for trade_id in trade_ids:
        _audit(session, "TRADE_REASSIGNED", f"Trade moved from {source.name} to {target.name}",
               intent, entity_id=str(trade_id), payload={
                   "from_book_id": str(source.book_id),
                   "to_book_id": str(target.book_id),
               })
    result = {"status": "reassigned", "moved": len(trade_ids), "target_book": target.name}
    log.info("trades_reassigned", count=len(trade_ids), from_book_id=intent["book_id"],
             to_book_id=intent["target_book_id"])
    return Outcome(REASSIGNED_EVENT, {
        "from_book_id": str(source.book_id), "to_book_id": str(target.book_id),
        "to_book_name": target.name, "trade_ids": [str(trade_id) for trade_id in trade_ids],
        "result": result,
    })


_EXECUTED = {
    "OPEN_TRADE": _opened,
    "CLOSE_TRADE": _closed,
    "REASSIGN_TRADES": _reassigned,
}


def executed(session, intent, plan, execution):
    """Audits an executed order and returns its outcome."""
    return _EXECUTED[intent["action_type"]](session, intent, plan, execution)

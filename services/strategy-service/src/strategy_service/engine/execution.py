"""The order worker: sends LIVE strategies' orders to Trade Action on its own thread.

The runner hands an order over without waiting; a full queue drops it. A strategy's
`open_order_id` is the client_request_id of the order that opened its trade, until a close
order for that trade is accepted.
"""

import queue
import threading
from dataclasses import dataclass
from decimal import Decimal

from desk_runtime import lifecycle
from desk_runtime.logging_config import get_logger

log = get_logger("strategy-service")

ORDER_QUEUE_SIZE = 1000
SEND_TRIES = 3
STATUS_TRIES = 5
PAUSE_SECONDS = 1.0
OPEN_TRADE = "OPEN_TRADE"
CLOSE_TRADE = "CLOSE_TRADE"


@dataclass(frozen=True)
class OpenOrder:
    strategy_id: str
    signal_id: str
    client_seen_price: float
    book_id: str
    asset_class: str
    symbol: str
    provider: str
    quantity: Decimal

    action = OPEN_TRADE


@dataclass(frozen=True)
class CloseOrder:
    strategy_id: str
    signal_id: str
    client_seen_price: float

    action = CLOSE_TRADE


class OrderWorker:
    """`send_order(body)` returns once Trade Action accepted the order, raising `unavailable`
    when the same request can be sent again and `refused` when the body is refused.
    `order_status(client_request_id)` is the order's status, None when Trade Action does not
    know it. `read_open_order` and `write_open_order` keep the strategy's open_order_id;
    `wait(seconds)` pauses and tells whether the service is stopping."""

    def __init__(self, send_order, order_status, read_open_order, write_open_order, audit, *,
                 unavailable: type[Exception], refused: type[Exception],
                 wait=lifecycle.wait_for_stop):
        self._send_order = send_order
        self._order_status = order_status
        self._read_open_order = read_open_order
        self._write_open_order = write_open_order
        self._audit = audit
        self._unavailable = unavailable
        self._refused = refused
        self._wait = wait
        self._queue = queue.Queue(maxsize=ORDER_QUEUE_SIZE)
        self._lock = threading.Lock()
        self._counts = {"sent": 0, "failed": 0, "dropped": 0}

    def open(self, *, strategy_id: str, signal_id: str, client_seen_price: float, book_id: str,
             asset_class: str, symbol: str, provider: str, quantity: Decimal) -> bool:
        """Hands an open order to the worker; False when the queue is full."""
        return self._put(OpenOrder(strategy_id, signal_id, client_seen_price, book_id,
                                   asset_class, symbol, provider, quantity))

    def close(self, *, strategy_id: str, signal_id: str, client_seen_price: float) -> bool:
        """Hands a close order to the worker; False when the queue is full."""
        return self._put(CloseOrder(strategy_id, signal_id, client_seen_price))

    def stats(self) -> dict:
        with self._lock:
            return {"depth": self._queue.qsize(), **self._counts}

    def run(self):
        while not lifecycle.stopping():
            try:
                order = self._queue.get(timeout=1)
            except queue.Empty:
                continue
            self.handle(order)

    def handle(self, order: OpenOrder | CloseOrder):
        try:
            if isinstance(order, OpenOrder):
                self._open(order)
            else:
                self._close(order)
        except Exception as error:
            log.exception("strategy_order_failed", strategy_id=order.strategy_id,
                          client_request_id=order.signal_id, action=order.action)
            self._failed(order, f"{type(error).__name__}: {error}")

    def _put(self, order) -> bool:
        try:
            self._queue.put_nowait(order)
            return True
        except queue.Full:
            self._count("dropped")
            self._audit(
                "TRADE_ACTION_FAILED", f"{order.action} not sent: the order queue is full",
                entity_id=order.strategy_id, correlation_id=order.signal_id, severity="WARNING",
                payload={"action": order.action, "client_request_id": order.signal_id,
                         "reason": "order queue full"},
            )
            return False

    def _open(self, order: OpenOrder):
        open_order_id = self._read_open_order(order.strategy_id)
        if open_order_id is not None:
            self._mismatch(order, open_order_id)
            return
        self._write_open_order(order.strategy_id, order.signal_id)
        try:
            self._retrying(self._send_order, {
                "action_type": OPEN_TRADE,
                "client_request_id": order.signal_id,
                "book_id": order.book_id,
                "asset_class": order.asset_class,
                "symbol": order.symbol,
                "side": "BUY",
                "quantity": format(order.quantity, "f"),
                "market_data_provider": order.provider,
                "source": "STRATEGY_SERVICE",
                "client_seen_price": str(order.client_seen_price),
            })
        except self._refused as error:
            self._write_open_order(order.strategy_id, None)
            self._failed(order, str(error))
            return
        except self._unavailable as error:
            self._failed(order, str(error), open_order_id=order.signal_id)
            return
        self._sent(order)

    def _close(self, order: CloseOrder):
        open_order_id = self._read_open_order(order.strategy_id)
        if open_order_id is None:
            self._mismatch(order, None)
            return
        trade_id = self._executed_trade(order, open_order_id)
        if trade_id is None:
            return
        try:
            self._retrying(self._send_order, {
                "action_type": CLOSE_TRADE,
                "client_request_id": order.signal_id,
                "trade_id": trade_id,
                "client_seen_price": str(order.client_seen_price),
            })
        except (self._unavailable, self._refused) as error:
            self._failed(order, str(error), open_order_id=open_order_id, trade_id=trade_id)
            return
        self._sent(order, open_order_id=open_order_id, trade_id=trade_id)
        self._write_open_order(order.strategy_id, None)

    def _executed_trade(self, order: CloseOrder, open_order_id: str) -> str | None:
        """The trade the open order executed, asking while it is RECEIVED; None after auditing
        why there is none. A REJECTED or unknown open order clears open_order_id."""
        for attempt in range(STATUS_TRIES):
            if attempt and self._wait(PAUSE_SECONDS):
                break
            try:
                status = self._retrying(self._order_status, open_order_id)
            except self._unavailable as error:
                self._failed(order, str(error), open_order_id=open_order_id)
                return None
            if status is None or status["order_status"] == "REJECTED":
                self._write_open_order(order.strategy_id, None)
                reason = ("Trade Action does not know the open order" if status is None
                          else status.get("reject_reason"))
                self._failed(order, f"open order not executed: {reason}",
                             open_order_id=open_order_id)
                return None
            if status["order_status"] == "EXECUTED":
                return status["trade_id"]
        self._failed(order, "open order still RECEIVED", open_order_id=open_order_id)
        return None

    def _retrying(self, call, argument):
        for attempt in range(SEND_TRIES):
            try:
                return call(argument)
            except self._unavailable:
                if attempt + 1 == SEND_TRIES or self._wait(PAUSE_SECONDS):
                    raise

    def _sent(self, order, **ids):
        self._count("sent")
        self._audit(
            "TRADE_ACTION_SENT", f"{order.action} accepted by Trade Action",
            entity_id=order.strategy_id, correlation_id=order.signal_id,
            payload=_payload(order, **ids),
        )

    def _failed(self, order, reason: str, **ids):
        self._count("failed")
        self._audit(
            "TRADE_ACTION_FAILED", f"{order.action} not sent: {reason}",
            entity_id=order.strategy_id, correlation_id=order.signal_id, severity="WARNING",
            payload=_payload(order, reason=reason, **ids),
        )

    def _mismatch(self, order, open_order_id: str | None):
        message = ("the strategy already has an open trade" if open_order_id is not None
                   else "the strategy has no open trade")
        self._audit(
            "POSITION_MISMATCH", f"{order.action} not sent: {message}",
            entity_id=order.strategy_id, correlation_id=order.signal_id, severity="WARNING",
            payload=_payload(order, open_order_id=open_order_id),
        )

    def _count(self, name: str):
        with self._lock:
            self._counts[name] += 1


def _payload(order, **fields) -> dict:
    return {"action": order.action, "client_request_id": order.signal_id,
            **{name: value for name, value in fields.items() if value is not None}}

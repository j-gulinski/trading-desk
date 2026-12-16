import uuid
from decimal import Decimal

from strategy_service.engine import execution
from strategy_service.engine.execution import CloseOrder, OpenOrder, OrderWorker

STRATEGY_ID = str(uuid.uuid4())
BOOK_ID = str(uuid.uuid4())
OPEN_ID = str(uuid.uuid4())
CLOSE_ID = str(uuid.uuid4())
TRADE_ID = str(uuid.uuid4())
OPEN = OpenOrder(STRATEGY_ID, OPEN_ID, 187.25, BOOK_ID, "EQUITY", "AAPL", "FINNHUB", Decimal("10"))
CLOSE = CloseOrder(STRATEGY_ID, CLOSE_ID, 190.5)


class Unavailable(Exception):
    pass


class Refused(Exception):
    pass


class TradeAction:
    """Trade Action and the strategy row in memory. `send_results` and `statuses` are used in
    turn; an exception in them is raised."""

    def __init__(self, open_order_id=None, send_results=(), statuses=()):
        self.open_order_id = open_order_id
        self.send_results = list(send_results)
        self.statuses = list(statuses)
        self.calls = []
        self.audits = []
        self.correlation_ids = []

    def send_order(self, body):
        self.calls.append(("send", body, self.open_order_id))
        result = self.send_results.pop(0) if self.send_results else None
        if isinstance(result, Exception):
            raise result

    def order_status(self, client_request_id):
        self.calls.append(("status", client_request_id))
        status = self.statuses.pop(0)
        if isinstance(status, Exception):
            raise status
        return status

    def read_open_order(self, strategy_id):
        return self.open_order_id

    def write_open_order(self, strategy_id, value):
        self.calls.append(("write", value))
        self.open_order_id = value

    def audit(self, event_type, message, *, entity_id=None, correlation_id=None, severity="INFO",
              payload=None):
        self.audits.append((event_type, severity, payload))
        self.correlation_ids.append(correlation_id)

    def worker(self, read_open_order=None, write_open_order=None):
        return OrderWorker(self.send_order, self.order_status,
                           read_open_order or self.read_open_order,
                           write_open_order or self.write_open_order, self.audit,
                           unavailable=Unavailable, refused=Refused, wait=lambda seconds: False)


def status(order_status, trade_id=None, reject_reason=None):
    return {"client_request_id": OPEN_ID, "order_status": order_status, "trade_id": trade_id,
            "reject_reason": reject_reason}


def database_down(*args):
    raise ConnectionError("database is down")


def test_open_writes_the_open_order_before_sending():
    trade_action = TradeAction()
    worker = trade_action.worker()
    worker.handle(OPEN)

    assert trade_action.calls == [("write", OPEN_ID), ("send", {
        "action_type": "OPEN_TRADE", "client_request_id": OPEN_ID, "book_id": BOOK_ID,
        "asset_class": "EQUITY", "symbol": "AAPL", "side": "BUY", "quantity": "10",
        "market_data_provider": "FINNHUB", "source": "STRATEGY_SERVICE",
        "client_seen_price": "187.25",
    }, OPEN_ID)]
    assert trade_action.open_order_id == OPEN_ID
    assert trade_action.audits == [("TRADE_ACTION_SENT", "INFO",
                                    {"action": "OPEN_TRADE", "client_request_id": OPEN_ID})]
    assert trade_action.correlation_ids == [OPEN_ID]
    assert worker.stats() == {"depth": 0, "sent": 1, "failed": 0, "dropped": 0}


def test_open_with_an_open_order_sends_nothing():
    trade_action = TradeAction(open_order_id=CLOSE_ID)
    trade_action.worker().handle(OPEN)

    assert trade_action.calls == []
    assert trade_action.audits == [("POSITION_MISMATCH", "WARNING", {
        "action": "OPEN_TRADE", "client_request_id": OPEN_ID, "open_order_id": CLOSE_ID,
    })]
    assert trade_action.correlation_ids == [OPEN_ID]


def test_open_that_keeps_failing_keeps_the_open_order():
    trade_action = TradeAction(send_results=[Unavailable("Trade Action returned HTTP 503")] * 3)
    worker = trade_action.worker()
    worker.handle(OPEN)

    assert [call[0] for call in trade_action.calls] == ["write", "send", "send", "send"]
    assert trade_action.open_order_id == OPEN_ID
    assert trade_action.audits == [("TRADE_ACTION_FAILED", "WARNING", {
        "action": "OPEN_TRADE", "client_request_id": OPEN_ID, "open_order_id": OPEN_ID,
        "reason": "Trade Action returned HTTP 503",
    })]
    assert trade_action.correlation_ids == [OPEN_ID]
    assert worker.stats()["failed"] == 1


def test_refused_open_clears_the_open_order_and_is_not_sent_again():
    trade_action = TradeAction(send_results=[Refused("book_id must be a UUID")])
    trade_action.worker().handle(OPEN)

    assert [call[0] for call in trade_action.calls] == ["write", "send", "write"]
    assert trade_action.open_order_id is None
    assert trade_action.audits == [("TRADE_ACTION_FAILED", "WARNING", {
        "action": "OPEN_TRADE", "client_request_id": OPEN_ID, "reason": "book_id must be a UUID",
    })]


def test_close_of_an_executed_open_sends_its_trade_id():
    trade_action = TradeAction(open_order_id=OPEN_ID, statuses=[status("EXECUTED", TRADE_ID)])
    trade_action.worker().handle(CLOSE)

    assert trade_action.calls == [("status", OPEN_ID), ("send", {
        "action_type": "CLOSE_TRADE", "client_request_id": CLOSE_ID, "trade_id": TRADE_ID,
        "client_seen_price": "190.5",
    }, OPEN_ID), ("write", None)]
    assert trade_action.open_order_id is None
    assert trade_action.audits == [("TRADE_ACTION_SENT", "INFO", {
        "action": "CLOSE_TRADE", "client_request_id": CLOSE_ID, "open_order_id": OPEN_ID,
        "trade_id": TRADE_ID,
    })]


def test_close_without_an_open_order_sends_nothing():
    trade_action = TradeAction()
    trade_action.worker().handle(CLOSE)

    assert trade_action.calls == []
    assert trade_action.audits == [("POSITION_MISMATCH", "WARNING",
                                    {"action": "CLOSE_TRADE", "client_request_id": CLOSE_ID})]


def test_close_waits_for_a_received_open():
    trade_action = TradeAction(open_order_id=OPEN_ID,
                               statuses=[status("RECEIVED"), status("RECEIVED"), status("EXECUTED", TRADE_ID)])
    trade_action.worker().handle(CLOSE)

    assert [call[0] for call in trade_action.calls] == ["status", "status", "status", "send", "write"]
    assert trade_action.calls[3][1]["trade_id"] == TRADE_ID
    assert trade_action.open_order_id is None
    assert [audit[0] for audit in trade_action.audits] == ["TRADE_ACTION_SENT"]


def test_close_of_an_open_still_received_keeps_the_open_order():
    trade_action = TradeAction(open_order_id=OPEN_ID,
                               statuses=[status("RECEIVED")] * execution.STATUS_TRIES)
    trade_action.worker().handle(CLOSE)

    assert [call[0] for call in trade_action.calls] == ["status"] * execution.STATUS_TRIES
    assert trade_action.open_order_id == OPEN_ID
    assert [audit[0] for audit in trade_action.audits] == ["TRADE_ACTION_FAILED"]


def test_close_of_a_rejected_or_unknown_open_clears_the_open_order():
    for answer, reason in ((status("REJECTED", reject_reason="price moved 2.00%"), "price moved 2.00%"),
                           (None, "Trade Action does not know the open order")):
        trade_action = TradeAction(open_order_id=OPEN_ID, statuses=[answer])
        trade_action.worker().handle(CLOSE)

        assert [call[0] for call in trade_action.calls] == ["status", "write"]
        assert trade_action.open_order_id is None
        assert trade_action.audits == [("TRADE_ACTION_FAILED", "WARNING", {
            "action": "CLOSE_TRADE", "client_request_id": CLOSE_ID, "open_order_id": OPEN_ID,
            "reason": f"open order not executed: {reason}",
        })]


def test_close_not_accepted_keeps_the_open_order():
    trade_action = TradeAction(open_order_id=OPEN_ID, statuses=[status("EXECUTED", TRADE_ID)],
                               send_results=[Unavailable("Trade Action unavailable")] * 3)
    trade_action.worker().handle(CLOSE)

    assert trade_action.open_order_id == OPEN_ID
    assert [audit[0] for audit in trade_action.audits] == ["TRADE_ACTION_FAILED"]
    assert trade_action.audits[0][2]["trade_id"] == TRADE_ID


def test_an_error_in_a_task_is_audited_and_the_worker_goes_on():
    trade_action = TradeAction()
    worker = trade_action.worker(read_open_order=database_down)
    worker.handle(OPEN)
    worker.handle(CLOSE)

    assert [audit[0] for audit in trade_action.audits] == ["TRADE_ACTION_FAILED"] * 2
    assert trade_action.audits[0][2]["reason"] == "ConnectionError: database is down"


def test_a_database_error_after_an_accepted_close_is_not_a_failed_send():
    trade_action = TradeAction(open_order_id=OPEN_ID, statuses=[status("EXECUTED", TRADE_ID)])
    worker = trade_action.worker(write_open_order=database_down)
    worker.handle(CLOSE)

    assert [audit[0] for audit in trade_action.audits] == ["TRADE_ACTION_SENT", "TRADE_ACTION_FAILED"]
    assert worker.stats()["sent"] == 1


def test_a_full_queue_drops_counts_and_audits():
    trade_action = TradeAction()
    worker = trade_action.worker()
    for _ in range(execution.ORDER_QUEUE_SIZE):
        assert worker.open(strategy_id=STRATEGY_ID, signal_id=OPEN_ID, client_seen_price=187.25,
                           book_id=BOOK_ID, asset_class="EQUITY", symbol="AAPL",
                           provider="FINNHUB", quantity=Decimal("10")) is True
    assert worker.close(strategy_id=STRATEGY_ID, signal_id=CLOSE_ID, client_seen_price=190.5) is False

    assert worker.stats() == {"depth": execution.ORDER_QUEUE_SIZE, "sent": 0, "failed": 0, "dropped": 1}
    assert trade_action.audits == [("TRADE_ACTION_FAILED", "WARNING", {
        "action": "CLOSE_TRADE", "client_request_id": CLOSE_ID, "reason": "order queue full",
    })]
    assert trade_action.correlation_ids == [CLOSE_ID]

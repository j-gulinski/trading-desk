"""One FIFO worker. Each order, its audit and its outcome commit together.

A retry always looks up the committed outcome first, including after an uncertain commit.
"""

import copy
import queue
import threading
import time

import structlog

from trade_action_service import order_queue, repository, trade_handlers
from trade_action_service.config import settings
from trade_action_service.trade_stream import wake_relay
from trade_action_service.trade_validation import (
    ORDER_EXPIRED, PLAN_ERRORS, PRE_TRADE_CHECKS, PRICED_ACTIONS, VALIDATORS, check_order_age,
)
from desk_domain.contract_data import with_close_metadata
from desk_runtime import lifecycle
from desk_runtime.db import is_database_unavailable, session_scope, sqlstate
from desk_runtime.event_log import append_event, first_outcome
from desk_runtime.logging_config import get_logger

log = get_logger(settings.runtime.service_name)

GET_TIMEOUT_SECONDS = 1.0


class _DrainExpired(Exception):
    """The shutdown drain ran out of time before this order finished."""


def execute_order(session, order, plan):
    """Executes a planned order at the price its checks accepted and returns what the outcome
    records: the new trade's id, the closed trade's book and time, or the moved trade ids.
    Returns None when the trade to close is no longer open."""
    if order.action_type == "OPEN_TRADE":
        trade_id = repository.insert_trade(
            session, plan["intent"], plan["instrument"], plan["provider"], plan["price"],
            plan["quote"],
        )
        if trade_id is None:
            # The outcome lookup found no event for this key, yet a trade holds it: a trade
            # written before the event log. Left for an operator, never repaired here.
            log.error("order key held by trade without outcome",
                      client_request_id=order.client_request_id)
            raise RuntimeError("a trade with this client_request_id has no outcome event")
        return {"trade_id": trade_id}
    if order.action_type == "CLOSE_TRADE":
        trade = plan["trade"]
        metadata = with_close_metadata(trade.trade_metadata, plan.get("close_provenance") or {})
        closed = repository.close_trade(session, trade.trade_id, plan["price"],
                                        plan["intent"].get("close_reason"), plan["quote"],
                                        metadata)
        if closed is None:
            return None
        return {"book_id": closed.book_id, "closed_at": closed.closed_at}
    return {"trade_ids": repository.reassign_active_trades(
        session, plan["source"].book_id, plan["target"].book_id,
    )}


def _run_order(session, order):
    # Validation rewrites parts of the intent (a model contract's symbol), so every attempt
    # starts from the order as received.
    intent = copy.deepcopy(order.payload)
    priced = order.action_type in PRICED_ACTIONS
    try:
        if priced:
            check_order_age(order, time.monotonic())
        with session.begin_nested():
            plan = {**VALIDATORS[order.action_type](session, intent), "intent": intent}
            if priced:
                check_order_age(order, time.monotonic())
                for check in PRE_TRADE_CHECKS:
                    check(plan)
            execution = execute_order(session, order, plan)
            # INSERT/UPDATE can themselves wait for locks. Roll back the effect and
            # any new instrument before recording an expiry in the outer transaction.
            if priced:
                check_order_age(order, time.monotonic())
    except PLAN_ERRORS as error:
        return trade_handlers.rejected(session, intent, str(error))
    if execution is None:
        return trade_handlers.rejected(session, intent, "trade is not open")
    return trade_handlers.executed(session, intent, plan, execution)


def _attempt(order, failure=None):
    with session_scope() as session:
        if first_outcome(session, order.client_request_id) is not None:
            return None
        if failure is None:
            outcome = _run_order(session, order)
        else:
            outcome = trade_handlers.failed(session, order.payload, failure)
        append_event(session, outcome.event_type, outcome.payload,
                     client_request_id=order.client_request_id)
    return outcome


class _Worker:
    """Loop state of the one worker thread."""

    def __init__(self):
        self.drain_deadline = None
        self.drained = 0
        self.waiting_since = None

    def run(self):
        order_queue.attach_worker(threading.current_thread())
        while True:
            if lifecycle.stopping():
                self._begin_drain()
                if time.monotonic() >= self.drain_deadline:
                    break
                try:
                    order = order_queue.orders.get_nowait()
                except queue.Empty:
                    break
            else:
                try:
                    order = order_queue.orders.get(timeout=GET_TIMEOUT_SECONDS)
                except queue.Empty:
                    continue
            self._handle(order)
        self._finish_drain()

    def _begin_drain(self):
        if self.drain_deadline is None:
            # Intake may already be closed by the stop callback; the drain counts from then.
            stopped_at = order_queue.stop_accepting()
            self.drain_deadline = stopped_at + settings.order_drain_seconds
            order_queue.set_worker_state("stopping")

    def _handle(self, order):
        structlog.contextvars.bind_contextvars(correlation_id=order.client_request_id)
        try:
            self._process(order)
        except _DrainExpired:
            # Stays pending; the drain summary lists it as dropped.
            pass
        except Exception:
            # The thread must outlive any failure; the key is released so it never sits
            # in pending, and the sender can resubmit after a 404.
            log.exception("order failed", client_request_id=order.client_request_id,
                          action_type=order.action_type)
            self._complete(order, "failed")
        finally:
            structlog.contextvars.unbind_contextvars("correlation_id")

    def _process(self, order):
        attempts = 0
        failure = None
        while True:
            try:
                outcome = _attempt(order, failure)
            except Exception as error:
                if is_database_unavailable(error):
                    self._wait_for_database(error)
                    continue
                if failure is not None:
                    raise
                attempts += 1
                log.warning("order attempt failed", client_request_id=order.client_request_id,
                            attempt=attempts, error=type(error).__name__, sqlstate=sqlstate(error),
                            exc_info=True)
                if attempts >= settings.order_max_attempts:
                    failure = type(error).__name__
                continue
            self._database_back()
            break

        if outcome is None:
            self._complete(order, None)
            return
        if failure is not None:
            counter = "failed"
        elif outcome.reason == ORDER_EXPIRED:
            counter = "expired"
        else:
            counter = "rejected" if outcome.reason else "executed"
        self._complete(order, counter)
        wake_relay()
        log.info("order outcome", client_request_id=order.client_request_id,
                 event_type=outcome.event_type, reason=outcome.reason, trade_id=outcome.trade_id)

    def _complete(self, order, counter):
        order_queue.done(order, counter)
        if lifecycle.stopping():
            self.drained += 1

    def _wait_for_database(self, error):
        if self.waiting_since is None:
            self.waiting_since = time.monotonic()
            order_queue.set_worker_state("waiting_for_database")
            log.warning("order database unavailable", error=type(error).__name__,
                        sqlstate=sqlstate(error), retry_seconds=settings.order_db_retry_seconds)
        if not lifecycle.stopping():
            lifecycle.wait_for_stop(settings.order_db_retry_seconds)
            return
        self._begin_drain()
        remaining = self.drain_deadline - time.monotonic()
        if remaining <= 0:
            raise _DrainExpired
        # The stop event is already set, so waiting on it would not pause.
        time.sleep(min(settings.order_db_retry_seconds, remaining))

    def _database_back(self):
        if self.waiting_since is not None:
            log.info("order database recovered",
                     waited_seconds=round(time.monotonic() - self.waiting_since, 2))
            self.waiting_since = None
            order_queue.set_worker_state("stopping" if lifecycle.stopping() else "running")

    def _finish_drain(self):
        dropped = order_queue.drop_pending()
        if dropped:
            log.warning("orders dropped at shutdown", client_request_ids=dropped,
                        dropped=len(dropped))
        log.info("order queue drained", drained=self.drained, dropped=len(dropped))


def run():
    """Target of the order-worker thread; returns after the shutdown drain."""
    _Worker().run()

"""One FIFO worker. Each order, its audit and its outcome commit together.

A retry always looks up the committed outcome first, including after an uncertain commit.
"""

import queue
import threading
import time

import structlog

from trade_action_service import order_queue, trade_handlers
from trade_action_service.config import settings
from trade_action_service.trade_stream import wake_relay
from desk_runtime import lifecycle
from desk_runtime.db import is_database_unavailable, session_scope, sqlstate
from desk_runtime.event_log import append_event, first_outcome
from desk_runtime.logging_config import get_logger

log = get_logger(settings.runtime.service_name)

GET_TIMEOUT_SECONDS = 1.0
ORDER_EXPIRED = "order expired"


class _DrainExpired(Exception):
    """The shutdown drain ran out of time before this order finished."""


def _check_age(order):
    if order.action_type != "REASSIGN_TRADES" and (
        time.monotonic() - order.received_monotonic > settings.order_max_age_seconds
    ):
        raise ValueError(ORDER_EXPIRED)


def _run_order(session, order):
    try:
        _check_age(order)
        # SQL can wait on locks. Roll back even a completed write if the price
        # expired while waiting, then commit the rejection in the outer transaction.
        with session.begin_nested():
            outcome = trade_handlers.ACTIONS[order.action_type](session, order)
            _check_age(order)
            return outcome
    except (ValueError, ArithmeticError) as error:
        return trade_handlers.rejected(session, order.payload, str(error))


def _attempt(order, failure=None):
    with session_scope() as session:
        if first_outcome(session, order.client_request_id) is not None:
            return None
        if failure is None:
            outcome = _run_order(session, order)
        else:
            outcome = trade_handlers.rejected(
                session, order.payload, trade_handlers.PROCESSING_FAILED, error=failure,
            )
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

"""Accepted trade actions waiting for the order worker.

The queue lives in process memory: an order is accepted without touching the database and
is lost if the process dies before the worker records its outcome. pending holds every
accepted order until its outcome is committed (queued or in the worker's hand), so a
repeated client_request_id is recognised and the status read can answer RECEIVED. The
service runs one process, so all request threads share this state.
"""

import queue
import threading
import time
from dataclasses import dataclass
from datetime import datetime

from desk_runtime.logging_config import get_logger
from trade_action_service.config import settings

log = get_logger(settings.runtime.service_name)

COUNTERS = ("accepted", "duplicates", "refused_full", "executed", "rejected", "failed",
            "expired", "dropped_at_shutdown")


@dataclass(frozen=True)
class Order:
    client_request_id: str
    action_type: str
    # The normalized request; each attempt works on its own copy.
    payload: dict
    received_at: datetime
    received_monotonic: float


orders = queue.Queue(maxsize=settings.order_queue_size)
_lock = threading.Lock()
# Insertion order is arrival order and one worker takes orders first in, first out, so the
# first entry is the oldest order still waiting.
_pending: dict[str, Order] = {}
_counts = dict.fromkeys(COUNTERS, 0)
_state = {"stopped_at": None, "worker": None, "worker_state": "running"}


def submit(order) -> str:
    """Queues the order: "accepted", "duplicate" (its key is already pending), "full" or
    "stopping". Never blocks and never touches the database."""
    with _lock:
        if _state["stopped_at"] is not None:
            return "stopping"
        if order.client_request_id in _pending:
            _counts["duplicates"] += 1
            return "duplicate"
        try:
            orders.put_nowait(order)
        except queue.Full:
            _counts["refused_full"] += 1
            return "full"
        _pending[order.client_request_id] = order
        _counts["accepted"] += 1
    log.info("order accepted", client_request_id=order.client_request_id,
             action_type=order.action_type)
    return "accepted"


def pending(client_request_id) -> Order | None:
    with _lock:
        return _pending.get(client_request_id)


def done(order, counter=None):
    """Releases the key once the order's outcome is committed (or it can have none)."""
    with _lock:
        _pending.pop(order.client_request_id, None)
        if counter is not None:
            _counts[counter] += 1


def stop_accepting():
    """Refuses every later submit; returns the monotonic time intake stopped."""
    with _lock:
        if _state["stopped_at"] is None:
            _state["stopped_at"] = time.monotonic()
        return _state["stopped_at"]


def drop_pending() -> list[str]:
    """Forgets every order still pending at shutdown and returns their keys."""
    with _lock:
        while True:
            try:
                orders.get_nowait()
            except queue.Empty:
                break
        keys = list(_pending)
        _pending.clear()
        _counts["dropped_at_shutdown"] += len(keys)
        return keys


def attach_worker(thread):
    with _lock:
        _state["worker"] = thread


def set_worker_state(state):
    with _lock:
        _state["worker_state"] = state


def worker_alive() -> bool:
    with _lock:
        thread = _state["worker"]
    return thread is not None and thread.is_alive()


def status() -> dict:
    with _lock:
        depth = orders.qsize()
        oldest = next(iter(_pending.values()), None)
        age = time.monotonic() - oldest.received_monotonic if oldest else 0
        thread = _state["worker"]
        return {
            "depth": depth,
            "capacity": orders.maxsize,
            "oldest_waiting_seconds": round(age, 3),
            "worker": _state["worker_state"] if thread and thread.is_alive() else "dead",
            "in_hand": len(_pending) - depth,
            **_counts,
        }


def health_fields() -> dict:
    current = status()
    return {
        "queue_depth": current["depth"],
        "oldest_waiting_seconds": current["oldest_waiting_seconds"],
        "worker": current["worker"],
    }

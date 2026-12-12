"""The trade event log: committed trade facts in trade_events, read back by offset.

Writers append inside their own transaction; one relay thread publishes committed events
to an EventHub in event_id order, and /trade-stream replays from an offset before going live.
desk_runtime cannot import desk_domain, so the table is reached through SQL here; the ORM
model in desk_domain.models only defines the schema.
"""

import queue
import threading
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from desk_runtime import lifecycle
from desk_runtime.db import session_scope
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger
from desk_runtime.serialization import to_json

log = get_logger("event_log")

# Advisory lock key held from the event INSERT to commit; see append_event.
TRADE_EVENTS_LOCK = 0x7472_6164_6576  # "tradev"
PAGE_SIZE = 500
RELAY_RETRY_SECONDS = 1.0
RELAY_MAX_RETRY_SECONDS = 10.0

_INSERT = text(
    "INSERT INTO trade_events (event_type, client_request_id, payload, created_at) "
    "VALUES (:event_type, :client_request_id, CAST(:payload AS JSONB), :created_at) "
    "RETURNING event_id"
)
_AFTER = text(
    "SELECT event_id, event_type, payload, created_at FROM trade_events "
    "WHERE event_id > :after_id ORDER BY event_id LIMIT :limit"
)
_FIRST_FOR_KEY = text(
    "SELECT event_id, event_type, payload, created_at FROM trade_events "
    "WHERE client_request_id = :client_request_id ORDER BY event_id LIMIT 1"
)

_relay_lock = threading.Lock()
_relay = {"last_event_id": None, "published_at": None}


@dataclass(frozen=True, slots=True)
class EventRecord:
    event_id: int
    event_type: str
    # The stream data: the stored payload with event_id and client_request_id.
    payload: dict
    created_at: datetime


def append_event(session, event_type, payload, client_request_id=None) -> int:
    """Adds an event to the caller's transaction and returns its event_id.

    Must be the last statement before commit. Identity values are taken at INSERT, but
    transactions can commit in another order, so a reader of "id > last seen" could skip
    an id that commits late. The advisory lock is held until commit or rollback, so ids
    become visible in commit order; rolled-back ids leave gaps, which readers tolerate.
    """
    session.flush()
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": TRADE_EVENTS_LOCK})
    return session.execute(_INSERT, {
        "event_type": event_type,
        "client_request_id": client_request_id,
        "payload": to_json({"client_request_id": client_request_id, **payload}),
        "created_at": utcnow(),
    }).scalar_one()


def _record(row):
    return EventRecord(row.event_id, row.event_type, {"event_id": row.event_id, **row.payload},
                       row.created_at)


def events_after(session, after_id, limit=PAGE_SIZE) -> list[EventRecord]:
    rows = session.execute(_AFTER, {"after_id": after_id, "limit": limit}).all()
    return [_record(row) for row in rows]


def first_outcome(session, client_request_id) -> EventRecord | None:
    """The first event written with this client_request_id: the outcome the key is bound to.
    Later events with the same key never replace it."""
    row = session.execute(_FIRST_FOR_KEY, {"client_request_id": client_request_id}).first()
    return _record(row) if row is not None else None


def last_event_id(session) -> int:
    """The newest event_id, 0 for an empty log."""
    return session.execute(text("SELECT COALESCE(MAX(event_id), 0) FROM trade_events")).scalar_one()


def _pages(after_id):
    """Every event after after_id, one short transaction per page; no connection is held
    while the caller handles a page."""
    while not lifecycle.stopping():
        with session_scope() as session:
            records = events_after(session, after_id)
        yield from records
        if len(records) < PAGE_SIZE:
            return
        after_id = records[-1].event_id


def relay_health():
    """/health fields: the last event_id the relay published and when it last published."""
    with _relay_lock:
        published_at = _relay["published_at"]
        return {
            "last_event_id": _relay["last_event_id"],
            "relay_last_published": published_at.isoformat() if published_at else None,
        }


def relay_started():
    """True once the relay has its start offset. A client registered before that could miss
    the events committed between its backlog read and the relay's first read."""
    with _relay_lock:
        return _relay["last_event_id"] is not None


def relay_events(hub, wake, scan_seconds=1.0):
    """Publishes committed events to hub in event_id order until the process stops.

    Starts after the newest event at startup. wake (a queue.Queue) is signalled after a
    local commit; events from other writers are picked up every scan_seconds.
    """
    published = None
    retry = RELAY_RETRY_SECONDS
    while not lifecycle.stopping():
        try:
            if published is None:
                with session_scope() as session:
                    published = last_event_id(session)
                with _relay_lock:
                    _relay["last_event_id"] = published
                log.info("event_relay_started", last_event_id=published)
            for record in _pages(published):
                hub.publish(record.event_type, record.payload, event_id=record.event_id)
                published = record.event_id
                with _relay_lock:
                    _relay.update(last_event_id=published, published_at=utcnow())
        except PoolTimeoutError:
            log.warning("event_relay_pool_timeout", last_event_id=published,
                        retry_seconds=RELAY_RETRY_SECONDS)
            lifecycle.wait_for_stop(RELAY_RETRY_SECONDS)
            continue
        except Exception:
            log.exception("event_relay_failed", last_event_id=published, retry_seconds=retry)
            lifecycle.wait_for_stop(retry)
            retry = min(retry * 2, RELAY_MAX_RETRY_SECONDS)
            continue
        retry = RELAY_RETRY_SECONDS
        try:
            wake.get(timeout=scan_seconds)
        except queue.Empty:
            pass


def event_stream(hub, after_id):
    """SSE frames for /trade-stream: every event after after_id, then live events.
    after_id None means live events only."""
    backlog = None if after_id is None else (lambda: _pages(after_id))
    return hub.subscribe(first_frame=": connected\n\n", backlog=backlog, after_id=after_id)

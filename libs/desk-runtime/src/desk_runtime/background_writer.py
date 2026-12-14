"""Batched writes of derived data on one writer thread, so producers never wait for the database.

The caller owns the transaction: write(batch) receives a list of whole put() items and opens
its own session. A key function lets a newer quote or usage total replace a pending write.
Orders and final valuations use synchronous transactions instead.
"""

import itertools
import threading
import time

from sqlalchemy.exc import InterfaceError, OperationalError

from desk_runtime import lifecycle
from desk_runtime.db import is_database_unavailable, sqlstate
from desk_runtime.logging_config import get_logger

log = get_logger("background_writer")


# Connection, transaction-conflict, resource and server-shutdown errors; anything else
# (statement timeout, disk full, constraint) would fail the same batch again.
RETRYABLE_SQLSTATE_PREFIXES = ("08", "40", "53", "57P")


def _retryable(exc):
    if is_database_unavailable(exc) or isinstance(exc, InterfaceError):
        return True
    if not isinstance(exc, OperationalError):
        return False
    code = sqlstate(exc)
    return code is not None and code.startswith(RETRYABLE_SQLSTATE_PREFIXES)


class BackgroundWriter:
    """One bounded, insertion-ordered buffer per writer. Only run() touches the database."""

    def __init__(self, name, write, key=None, max_items=10_000, batch_size=200,
                 flush_interval=0.2):
        self.name = name
        self._write = write
        self._key = key
        self._max_items = max_items
        self._batch_size = batch_size
        self._interval = flush_interval
        self._pending = {}
        self._counts = dict(dropped=0, replaced=0, failed_items=0, written=0, batches=0)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._deadline = None

    def put(self, item):
        # Independent rows get unique keys. A quote or ledger uses its natural key.
        key = self._key(item) if self._key else object()
        with self._lock:
            full = len(self._pending) >= self._max_items and key not in self._pending
            if self._deadline is not None or full:
                self._counts["dropped"] += 1
                return False
            if key in self._pending:
                self._counts["replaced"] += 1
            self._pending[key] = item
            if len(self._pending) >= self._batch_size:
                self._wake.set()
        return True

    def stats(self):
        with self._lock:
            return {"depth": len(self._pending), **self._counts}

    def _stop(self):
        with self._lock:
            # Leave two seconds of the default five-second shutdown for worker exit.
            self._deadline = time.monotonic() + 3
        self._wake.set()

    def _flush(self):
        # Keeping the batch in the buffer until commit also preserves FIFO across retries.
        with self._lock:
            batch = list(itertools.islice(self._pending.items(), self._batch_size))
        if not batch:
            return 0
        try:
            self._write([item for _, item in batch])
            counter = "written"
        except Exception as error:
            if _retryable(error):
                raise
            log.exception("background_write_failed", writer=self.name, items=len(batch))
            counter = "failed_items"

        with self._lock:
            for key, item in batch:
                # A newer value may have arrived while the database was busy.
                if self._pending[key] is item:
                    del self._pending[key]
            self._counts[counter] += len(batch)
            if counter == "written":
                self._counts["batches"] += 1
        return len(batch)

    def run(self):
        lifecycle.on_stop(self._stop)
        reported = 0
        while self._deadline is None or time.monotonic() < self._deadline:
            if self._deadline is None:
                self._wake.wait(self._interval)
                self._wake.clear()
            try:
                written = self._flush()
            except Exception as error:
                log.warning("background_write_retrying", writer=self.name,
                            error=type(error).__name__, sqlstate=sqlstate(error))
                if self._deadline is None:
                    lifecycle.wait_for_stop(1)
                elif time.monotonic() + 1 < self._deadline:
                    time.sleep(1)
                else:
                    break
                continue
            if written == self._batch_size:
                self._wake.set()
            stats = self.stats()
            if self._deadline is not None and not stats["depth"]:
                break
            if stats["dropped"] != reported:
                reported = stats["dropped"]
                log.warning("background_writer_dropped", writer=self.name, total=reported)
        with self._lock:
            self._counts["dropped"] += len(self._pending)
            self._pending.clear()
        log.info("background_writer_stopped", writer=self.name, **self.stats())

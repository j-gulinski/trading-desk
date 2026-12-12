"""Process lifecycle: the stop signal, background threads and readiness checks.

The server sets the stop signal when the worker receives SIGTERM (or leaves its loop for
any other reason). Background loops wait on it instead of sleeping; stop callbacks run on
their own thread, never inside the signal handler.
"""

import threading

from desk_runtime.logging_config import get_logger

log = get_logger("lifecycle")

_stop = threading.Event()
_lock = threading.Lock()
_stop_callbacks = []
_callbacks_dispatched = False
_readiness_checks = {}
_health_fields = []


def stopping():
    return _stop.is_set()


def wait_for_stop(seconds):
    """Sleeps up to `seconds`; returns True as soon as the process is stopping."""
    return _stop.wait(seconds)


def request_stop():
    # Called from the worker's SIGTERM handler: only sets the event.
    _stop.set()


def on_stop(callback):
    """Runs callback() once after the stop signal: on the stop thread, or right here when
    the stop thread has already run the registered callbacks."""
    with _lock:
        if not _callbacks_dispatched:
            _stop_callbacks.append(callback)
            return
    _run_callback(callback)


def _run_callback(callback):
    try:
        callback()
    except Exception:
        log.exception("stop_callback_failed", callback=getattr(callback, "__qualname__", repr(callback)))


def start_thread(name, target, *args):
    """Starts a named non-daemon thread; target must return soon after the stop signal."""

    def run():
        try:
            target(*args)
        except Exception:
            log.exception("background_thread_failed", thread=name)

    thread = threading.Thread(target=run, name=name)
    thread.start()
    return thread


def add_readiness_check(name, check):
    """check() -> bool; the service is ready only while every check returns True."""
    with _lock:
        _readiness_checks[name] = check


def add_health_fields(fields):
    """fields() -> dict merged into every /health response."""
    with _lock:
        _health_fields.append(fields)


def readiness():
    """Returns (ready, failed check names, extra health fields)."""
    with _lock:
        checks = dict(_readiness_checks)
        field_sources = list(_health_fields)
    failed = ["stopping"] if stopping() else []
    for name, check in checks.items():
        try:
            passed = check()
        except Exception:
            log.exception("readiness_check_failed", check=name)
            passed = False
        if not passed:
            failed.append(name)
    fields = {}
    for source in field_sources:
        fields.update(source())
    return not failed, failed, fields


def start_stop_thread():
    def run():
        global _callbacks_dispatched
        _stop.wait()
        with _lock:
            _callbacks_dispatched = True
            callbacks = list(_stop_callbacks)
            _stop_callbacks.clear()
        for callback in callbacks:
            _run_callback(callback)

    return start_thread("stop-callbacks", run)

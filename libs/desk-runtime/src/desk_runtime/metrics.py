"""Request ids and request metrics of a service.

Every request gets a request id, bound into the structlog context while it runs and echoed in
the X-Request-ID response header. Latency is measured until the response starts (routing,
handler and error rendering), so a streamed body is never timed. Probe paths and event
streams stay out of the counters and the latency buffer. A service can add named sections of
its own to the /metrics body.
"""

import math
import re
import threading
import time
import uuid
from collections import deque

import structlog

from desk_runtime.http import json_response
from desk_runtime.logging_config import get_logger

SAMPLE_LIMIT = 1000
WINDOW_SECONDS = 300
UNTRACKED_PATHS = frozenset(("/health", "/health/live", "/health/ready", "/metrics"))
REQUEST_ID_HEADER = "X-Request-ID"
VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
PERCENTILES = (("p50", 0.50), ("p95", 0.95), ("p99", 0.99))

log = get_logger("http")

_lock = threading.Lock()
_samples = deque(maxlen=SAMPLE_LIMIT)  # (monotonic end, duration in ms), oldest first
_counts = {"total": 0, "server_errors": 0, "client_errors": 0}
_started = time.monotonic()
_service_name = None
_sections = {}


def record(status, duration_ms, finished_at):
    with _lock:
        _samples.append((finished_at, duration_ms))
        _counts["total"] += 1
        if status >= 500:
            _counts["server_errors"] += 1
        elif status >= 400:
            _counts["client_errors"] += 1


def add_section(name, section):
    """section() -> dict, added to every /metrics body under `name`."""
    with _lock:
        _sections[name] = section


def percentiles(values):
    """p50, p95, p99 (nearest rank) and max of `values`, rounded to 2 decimals; None when empty."""
    ordered = sorted(values)
    summary = {}
    for name, fraction in PERCENTILES:
        rank = max(0, math.ceil(fraction * len(ordered)) - 1)
        summary[name] = round(ordered[rank], 2) if ordered else None
    summary["max"] = round(ordered[-1], 2) if ordered else None
    return summary


def snapshot(now=None):
    """The /metrics body: counters since start and percentiles over the last WINDOW_SECONDS,
    then the service's own sections."""
    now = time.monotonic() if now is None else now
    with _lock:
        while _samples and now - _samples[0][0] > WINDOW_SECONDS:
            _samples.popleft()
        durations = [duration for _, duration in _samples]
        counts = dict(_counts)
        sections = dict(_sections)
    body = {
        "service": _service_name,
        "uptime_seconds": round(now - _started, 1),
        "requests": counts,
        "latency_ms": {"window_seconds": WINDOW_SECONDS, "samples": len(durations),
                       **percentiles(durations)},
    }
    for name, section in sections.items():
        body[name] = section()
    return body


def _request_id(environ):
    incoming = environ.get("HTTP_X_REQUEST_ID", "")
    return incoming if VALID_REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex


def _finish(environ, status_line, headers, started_ns):
    status = int(status_line.split(" ", 1)[0])
    duration_ms = (time.perf_counter_ns() - started_ns) / 1_000_000
    path = environ.get("PATH_INFO", "")
    if path in UNTRACKED_PATHS:
        return
    content_type = next((value for name, value in headers if name.lower() == "content-type"), "")
    if content_type.startswith("text/event-stream"):
        return
    record(status, duration_ms, time.monotonic())
    if status >= 500:
        log.warning("http_server_error", method=environ.get("REQUEST_METHOD"), path=path,
                    status=status, duration_ms=round(duration_ms, 2))


def install_request_tracking(app, service_name):
    """Adds GET /metrics to the Bottle app and returns the WSGI callable that serves it.

    Bottle's after_request hook runs before an uncaught exception becomes the 500 response,
    and an error response replaces the headers set so far; only the final start_response
    sees the status and headers of every response.
    """
    global _service_name
    _service_name = service_name
    app.route("/metrics")(lambda: json_response(snapshot()))

    def tracked(environ, start_response):
        started_ns = time.perf_counter_ns()
        request_id = _request_id(environ)
        # gthread reuses its threads, so the context of an earlier request is dropped first.
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        def start(status_line, headers, exc_info=None):
            headers.append((REQUEST_ID_HEADER, request_id))
            _finish(environ, status_line, headers, started_ns)
            return start_response(status_line, headers, exc_info)

        try:
            return app(environ, start)
        finally:
            structlog.contextvars.clear_contextvars()

    return tracked

import json
import threading
import time
import urllib.error
import urllib.request
from functools import partial
from http.client import HTTPException

from desk_runtime import metrics
from desk_runtime.background_writer import BackgroundWriter
from desk_runtime.db import database_ready
from desk_runtime.functions import get_iso_timestamp, utcnow
from desk_runtime.lifecycle import wait_for_stop
from desk_runtime.logging_config import get_logger
from desk_domain.audit import AuditEvent, write_audits
from monitoring_service.config import POLL_INTERVAL_SECONDS, settings

log = get_logger(settings.runtime.service_name)
lock = threading.Lock()
state = {}

DB_TARGET_NAME = "postgres"
FAILURES_BEFORE_DOWN = 3

audit_writer = BackgroundWriter("audit-writer", write_audits)


def _audit(event_type, message, **fields):
    """Queues an audit entry timed now; the audit writer stores it later."""
    audit_writer.put(AuditEvent(settings.runtime.service_name, event_type, message, utcnow(), **fields))


def get_state():
    with lock:
        current = dict(state)
    own_p95 = metrics.snapshot()["latency_ms"]["p95"]
    current[settings.runtime.service_name] = {
        **_status_entry("UP", None, own_p95), "last_checked": get_iso_timestamp(),
    }
    return current


def classify(health_status, p95_ms, threshold_ms, signal_p95_ms=None, signal_threshold_ms=None):
    """Returns (status, reason): a target not UP keeps its health status; an UP target whose
    HTTP p95 or signal p95 is above its threshold is DEGRADED, and the reason names each one
    above."""
    if health_status != "UP":
        return health_status, None
    reasons = []
    if p95_ms is not None and p95_ms > threshold_ms:
        reasons.append(f"p95 {p95_ms:g} ms above {threshold_ms:g} ms")
    if signal_p95_ms is not None and signal_p95_ms > signal_threshold_ms:
        reasons.append(f"signal p95 {signal_p95_ms:g} ms above {signal_threshold_ms:g} ms")
    if reasons:
        return "DEGRADED", "; ".join(reasons)
    return "UP", None


def _status_entry(health_status, error, p95_ms, metrics_error=None, signals=None):
    """`signals` is None for a target whose /metrics has no signals section, else its
    `signal_p95_ms` and `stream`, which the entry carries."""
    signal_p95_ms = None if signals is None else signals["signal_p95_ms"]
    status, reason = classify(health_status, p95_ms, settings.degraded_p95_ms,
                              signal_p95_ms, settings.degraded_signal_p95_ms)
    entry = {"status": status, "p95_ms": p95_ms}
    if signals is not None:
        entry.update(signals)
    if error is not None:
        entry["error"] = error
    if reason is not None:
        entry["reason"] = reason
    if metrics_error is not None:
        entry["metrics_error"] = metrics_error
    return entry


def _json_body(response):
    try:
        body = json.loads(response.read())
    except json.JSONDecodeError:
        return None
    return body if isinstance(body, dict) else None


def _service_status(url):
    """Returns (status, error); a not-ready service answers 503 with the failed checks."""
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            body = _json_body(response)
    except urllib.error.HTTPError as error:
        body = _json_body(error)
        if error.code != 503 or body is None:
            raise
        failed = ", ".join(body.get("failed") or ()) or "unknown check"
        return body.get("status", "DOWN"), f"not ready: {failed}"
    status = (body or {}).get("status", "UNKNOWN")
    return status, None if status == "UP" else f"status {status}"


def _number(name, value):
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
        raise ValueError(f"{name} {value!r} is not a number")
    return value


def _object(name, value):
    if value is not None and not isinstance(value, dict):
        raise ValueError(f"{name} {value!r} is not an object")
    return value or {}


def _metrics(url):
    """(HTTP p95 in ms, None or the signals section's `signal_p95_ms` and `stream`)."""
    with urllib.request.urlopen(url, timeout=3) as response:
        body = _json_body(response) or {}
    p95_ms = _number("p95", _object("latency_ms", body.get("latency_ms")).get("p95"))
    if body.get("signals") is None:
        return p95_ms, None
    section = _object("signals", body["signals"])
    signal_p95_us = _number("signal p95", _object("latency_us", section.get("latency_us")).get("p95"))
    signal_p95_ms = None if signal_p95_us is None else round(signal_p95_us / 1000, 3)
    return p95_ms, {"signal_p95_ms": signal_p95_ms, "stream": section.get("stream")}


def _check_service(base_url):
    """A failed /metrics read leaves an UP service UP without p95 and signal fields."""
    started = time.monotonic()
    status, error = _service_status(base_url + "/health")
    response_time_ms = int((time.monotonic() - started) * 1000)
    p95_ms, signals, metrics_error = None, None, None
    if status == "UP":
        try:
            p95_ms, signals = _metrics(base_url + "/metrics")
        except (OSError, ValueError, HTTPException) as exc:
            metrics_error = f"{type(exc).__name__}: {exc}"
    entry = _status_entry(status, error, p95_ms, metrics_error, signals)
    return {**entry, "response_time_ms": response_time_ms}


def _database_status():
    started = time.monotonic()
    ready = database_ready()
    entry = {"status": "UP" if ready else "DOWN", "p95_ms": None,
             "response_time_ms": int((time.monotonic() - started) * 1000)}
    if not ready:
        entry["error"] = "database did not answer"
    return entry


def _watch(name, check):
    failures, down, degraded = 0, False, False
    while True:
        try:
            entry = check()
            error = entry.get("error")
        except Exception as exc:
            error = type(exc).__name__
            entry = _status_entry("DOWN", str(exc), None)
        entry["last_checked"] = get_iso_timestamp()
        with lock:
            state[name] = entry
        # DEGRADED is a latency signal, not a failure: it never counts towards DOWN.
        if entry["status"] == "DEGRADED" and not degraded:
            log.warning("dependency_degraded", target=name, reason=entry["reason"])
        elif degraded and entry["status"] == "UP":
            log.info("dependency_degraded_cleared", target=name, p95_ms=entry["p95_ms"])
        degraded = entry["status"] == "DEGRADED"
        if error is None:
            failures = 0
            if down:
                down = False
                log.info("dependency_recovered", target=name)
                _audit("DEPENDENCY_RECOVERED", f"{name} is back UP", entity_type="SERVICE", entity_id=name)
        else:
            failures += 1
            if failures >= FAILURES_BEFORE_DOWN and not down:
                down = True
                log.warning("dependency_down", target=name, error=error)
                _audit("DEPENDENCY_DOWN", f"{name} is DOWN: {error}", entity_type="SERVICE",
                       entity_id=name, severity="ERROR")
        if wait_for_stop(POLL_INTERVAL_SECONDS):
            return


def watchers():
    checks = {name: partial(_check_service, url) for name, url in settings.targets.items()}
    checks[DB_TARGET_NAME] = _database_status
    return {f"watch-{name}": partial(_watch, name, check) for name, check in checks.items()}

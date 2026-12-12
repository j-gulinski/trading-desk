import json
import threading
import urllib.request

from desk_domain.audit import AuditEvent, write_audits
from desk_runtime.background_writer import BackgroundWriter
from desk_runtime.functions import utcnow
from desk_runtime.lifecycle import add_readiness_check
from desk_runtime.logging_config import get_logger
from desk_runtime.streams import follow_stream
from blotter_service import live_valuations
from blotter_service.config import settings

log = get_logger(settings.runtime.service_name)
stream_ready = threading.Event()
add_readiness_check("valuation_stream", stream_ready.is_set)
audit_writer = BackgroundWriter("audit-writer", write_audits)


def _audit(event_type, message, severity="INFO"):
    """Queues an audit entry timed now; the audit writer stores it later."""
    audit_writer.put(AuditEvent(
        settings.runtime.service_name, event_type, message, utcnow(), severity=severity,
    ))


def _reconcile_valuations():
    with urllib.request.urlopen(settings.valuation_snapshot_url, timeout=10) as response:
        rows = json.loads(response.read())
    if not isinstance(rows, list):
        raise ValueError("valuation snapshot is not a list")
    live_valuations.replace_all(rows)
    log.info("valuations_reconciled", valuations=len(rows), live=live_valuations.count())


def _handle(event_type, valuation, _checkpoint):
    if event_type == "valuation_update":
        live_valuations.record(valuation)


def _set_connected(connected):
    if connected:
        _audit("STREAM_CONNECTED", "Connected to valuation stream")
    else:
        _audit("STREAM_DISCONNECTED", "Valuation stream disconnected", severity="WARNING")


def valuation_stream_consumer():
    follow_stream(settings.valuation_stream_url, _reconcile_valuations, _handle, _set_connected, log, stream_ready)

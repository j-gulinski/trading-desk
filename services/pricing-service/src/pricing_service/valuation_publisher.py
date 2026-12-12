import threading

from pricing_service.state import state
from pricing_service.config import VALUATION_STREAM_QUEUE_SIZE, settings
from desk_runtime.logging_config import get_logger
from desk_runtime.streams import EventHub

log = get_logger(settings.runtime.service_name)
_publish_lock = threading.Lock()
hub = EventHub(log, VALUATION_STREAM_QUEUE_SIZE)


def publish_valuation(valuation):
    # Keep a late tick from overtaking a close between the state check and enqueue.
    with _publish_lock:
        if valuation.is_final or state.is_current_valuation(valuation):
            hub.publish("valuation_update", valuation)


def publish_book_risk(metrics):
    hub.publish("book_risk_update", metrics)

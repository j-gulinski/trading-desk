"""The trade event stream: the hub behind /trade-stream and the relay that feeds it."""

import queue

from desk_runtime.event_log import relay_events
from desk_runtime.logging_config import get_logger
from desk_runtime.streams import EventHub
from trade_action_service.config import settings

log = get_logger(settings.runtime.service_name)
hub = EventHub(log)
_wake = queue.Queue(maxsize=1)


def wake_relay():
    """Lets the relay read the log now instead of at its next scan."""
    try:
        _wake.put_nowait(None)
    except queue.Full:
        pass


def relay():
    relay_events(hub, _wake)

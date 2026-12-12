"""The trade event stream: the hub behind /trade-stream and the relay that feeds it."""

import threading

from desk_runtime.event_log import relay_events
from desk_runtime.lifecycle import on_stop
from desk_runtime.logging_config import get_logger
from desk_runtime.streams import EventHub
from trade_action_service.config import settings

log = get_logger(settings.runtime.service_name)
hub = EventHub(log)
relay_wakeup = threading.Event()
on_stop(relay_wakeup.set)


def relay():
    relay_events(hub, relay_wakeup)

"""signal_update events: built from a state change or from a series turning stale, stamped and
published once to every subscriber of GET /signals/stream."""

import time
import uuid

from desk_runtime.functions import utcnow
from desk_runtime.streams import EventHub

from strategy_service.engine.running import RunningStrategy
from strategy_service.engine.series import STALE_DATA
from strategy_service.strategies import SignalState

SIGNAL_UPDATE = "signal_update"


def signal_event(running: RunningStrategy, previous_state: str, entry: dict, received_at) -> dict:
    """The event for a state change on a closed bar; the same strategy and bar give the same id."""
    return {
        "signal_id": str(uuid.uuid5(uuid.UUID(running.strategy_id), entry["bar_time"].isoformat())),
        "strategy_id": running.strategy_id,
        "type": running.strategy_type,
        "symbol": running.key.symbol,
        "market_data_provider": running.key.provider,
        "bar_interval_seconds": running.key.interval_seconds,
        "bar_time": entry["bar_time"],
        "price": entry["close"],
        "previous_state": str(previous_state),
        "state": str(entry["state"]),
        "reason": entry["reason"],
        "indicators": entry["indicators"],
        "quote_received_at": received_at,
    }


def stale_event(running: RunningStrategy, entry: dict, received_at) -> dict:
    """WAIT on the strategy's last bar while its data is stale; its id differs from the id of a
    state change on that bar."""
    signal_id = uuid.uuid5(uuid.UUID(running.strategy_id), f"{entry['bar_time'].isoformat()} {STALE_DATA}")
    return {
        **signal_event(running, running.strategy.state, entry, received_at),
        "signal_id": str(signal_id),
        "state": str(SignalState.WAIT),
        "reason": STALE_DATA,
    }


class Publisher:
    def __init__(self, hub: EventHub, clock=utcnow, monotonic=time.monotonic):
        self.hub = hub
        self.clock = clock
        self.monotonic = monotonic

    def publish(self, event: dict, t0: float) -> dict:
        """Stamps the event as it is handed to subscribers (t2) and publishes it."""
        t2 = self.monotonic()
        event = {**event, "emitted_at": self.clock(), "latency_us": round((t2 - t0) * 1_000_000)}
        self.hub.publish(SIGNAL_UPDATE, event)
        return event

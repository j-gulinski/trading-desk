"""The Market Data stream: one connection, each event parsed once and handed to the runner.

The client owns the connection state; the runner only hears about events and about each new
connection, after which its live series load what they missed.
"""

import threading
import time

from desk_runtime.functions import utcnow
from desk_runtime.streams import follow_stream

from strategy_service.market.bars import parse_event
from strategy_service.market.history import MarketDataUnavailable


class StreamClient:
    def __init__(self, url: str, snapshot, observe, reconnected, audit, log, clock=utcnow,
                 monotonic=time.monotonic):
        """snapshot() reads each pair's freshness from Market Data; observe(event, t0,
        received_at) and reconnected(freshness) reach the runner; audit(event_type, message,
        severity=) reaches the writer."""
        self.url = url
        self._snapshot = snapshot
        self._observe = observe
        self._reconnected = reconnected
        self._audit = audit
        self._log = log
        self._clock = clock
        self._monotonic = monotonic
        self.ready = threading.Event()
        self.connected = False
        self.connections = 0
        self.last_event_at = None

    def run(self):
        follow_stream(self.url, self._reconcile, self._handle, self._on_state, self._log, self.ready)

    def health(self) -> dict:
        return {"market_data_stream": {
            "connected": self.connected,
            "reconnects": max(0, self.connections - 1),
            "last_event_at": self.last_event_at,
        }}

    def _handle(self, event_type, data, _checkpoint):
        t0 = self._monotonic()
        received_at = self._clock()
        self.last_event_at = received_at
        try:
            event = parse_event(event_type, data)
        except Exception:
            self._log.exception("stream_event_unreadable", event_type=event_type)
            return
        if event is not None:
            self._observe(event, t0, received_at)

    def _reconcile(self):
        try:
            freshness = self._snapshot()
        except MarketDataUnavailable as error:
            self._log.warning("market_snapshot_unavailable", error=str(error))
            freshness = {}
        self._reconnected(freshness)

    def _on_state(self, connected: bool):
        self.connected = connected
        if not connected:
            self._audit("STREAM_DISCONNECTED", "Market data stream disconnected", severity="WARNING")
            return
        self.connections += 1
        if self.connections == 1:
            self._audit("STREAM_CONNECTED", "Connected to market data stream")
        else:
            self._audit("STREAM_RECONNECTED", "Reconnected to market data stream",
                        payload={"reconnects": self.connections - 1})

"""The history thread: fetches Market Data history and hands the result to the runner.

It never touches a series. Requests wait on a schedule, so one failing pair or a refresh planned
for later does not hold up the first fetch of another.
"""

import heapq
import itertools
import queue
import time
from dataclasses import dataclass
from datetime import timedelta

from desk_runtime import lifecycle
from desk_runtime.functions import utcnow

from strategy_service.engine.messages import HistoryFailed, HistoryLoaded
from strategy_service.engine.series import SeriesKey
from strategy_service.market.history import MarketDataUnavailable

# Market Data rejects a quote history `from` older than 5000 minutes by its own clock; the margin
# keeps a request computed here inside that window.
HISTORY_WINDOW_MINUTES = 4990
HISTORY_FIRST_RETRY_SECONDS = 5
HISTORY_MAX_RETRY_SECONDS = 900


@dataclass(frozen=True)
class HistoryRequest:
    key: SeriesKey
    series_id: int
    kind: str
    attempt: int
    refresh: bool = False
    delay_seconds: float = 0.0


class HistoryLoader:
    def __init__(self, fetch, deliver, clock=utcnow):
        """fetch(key, kind, since) -> (observations, freshness); deliver(message) reaches the runner."""
        self._fetch = fetch
        self._deliver = deliver
        self._clock = clock
        self._requests = queue.Queue()

    def request(self, key, series_id, kind, attempt, refresh=False, delay_seconds=0.0):
        """Loads the series' history after the retry delay of `attempt` or `delay_seconds`,
        whichever is longer; the quote window is measured when the fetch starts."""
        self._requests.put(HistoryRequest(key, series_id, kind, attempt, refresh, delay_seconds))

    def run(self):
        due = []
        order = itertools.count()
        while not lifecycle.stopping():
            wait = 1.0 if not due else min(1.0, max(0.0, due[0][0] - time.monotonic()))
            try:
                request = self._requests.get(timeout=wait) if wait else self._requests.get_nowait()
                delay = max(retry_delay(request.attempt), request.delay_seconds)
                heapq.heappush(due, (time.monotonic() + delay, next(order), request))
            except queue.Empty:
                pass
            while due and due[0][0] <= time.monotonic() and not lifecycle.stopping():
                self.load(heapq.heappop(due)[2])

    def load(self, request: HistoryRequest):
        key = request.key
        since = self._clock() - timedelta(minutes=HISTORY_WINDOW_MINUTES)
        try:
            observations, freshness = self._fetch(key, request.kind, since)
        except MarketDataUnavailable as error:
            self._deliver(HistoryFailed(key, request.series_id, request.attempt, str(error), request.refresh))
            return
        self._deliver(HistoryLoaded(key, request.series_id, observations, freshness, request.refresh))


def retry_delay(attempt: int) -> float:
    if attempt == 0:
        return 0.0
    return min(HISTORY_FIRST_RETRY_SECONDS * 2 ** (attempt - 1), HISTORY_MAX_RETRY_SECONDS)

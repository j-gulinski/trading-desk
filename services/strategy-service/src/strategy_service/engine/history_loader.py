"""The history thread: fetches a series' history and hands the result to the runner.

It never touches a series. Requests wait on a schedule, so one failing pair or a refresh planned
for later does not hold up the first fetch of another.
"""

import heapq
import itertools
import queue
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from desk_runtime import lifecycle
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger

from strategy_service.engine.messages import HistoryFailed, HistoryLoaded
from strategy_service.engine.series import SeriesKey
from strategy_service.market.bars import ProviderBar
from strategy_service.market.history import MarketDataUnavailable

log = get_logger("strategy-service")

# Market Data rejects a quote history `from` older than 5000 minutes by its own clock; the margin
# keeps a request computed here inside that window.
HISTORY_WINDOW_MINUTES = 4990
HISTORY_FIRST_RETRY_SECONDS = 5
HISTORY_MAX_RETRY_SECONDS = 900


@dataclass(frozen=True)
class HistoryRequest:
    """`stored_bars` also reads the series' stored bars from its oldest anchor: for a series
    new to this process, or one with a strategy to replay from its anchor. `after` is the newest
    observation the series holds."""

    key: SeriesKey
    series_id: int
    kind: str
    attempt: int
    stored_bars: bool = False
    after: datetime | None = None
    refresh: bool = False
    delay_seconds: float = 0.0


class HistoryLoader:
    def __init__(self, fetch, read_stored, deliver, clock=utcnow, monotonic=time.monotonic):
        """fetch(key, kind, since) -> observations from Market Data; read_stored(key) -> the
        series' stored bars from its oldest anchor; deliver(message) reaches the runner."""
        self._fetch = fetch
        self._read_stored = read_stored
        self._deliver = deliver
        self._clock = clock
        self._monotonic = monotonic
        self._requests = queue.Queue()

    def request(self, key, series_id, kind, attempt, *, stored_bars=False, after=None,
                refresh=False, delay_seconds=0.0):
        """Loads the series' history after the retry delay of `attempt` or `delay_seconds`,
        whichever is longer; the quote window is measured when the fetch starts."""
        self._requests.put(HistoryRequest(key, series_id, kind, attempt, stored_bars, after, refresh,
                                           delay_seconds))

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
        try:
            stored = self._read_stored(key) if request.stored_bars else []
            observations = self._fetch(key, request.kind, self._since(request, stored))
        except MarketDataUnavailable as error:
            self._failed(request, str(error))
            return
        except Exception as error:
            log.exception("history_load_failed", provider=key.provider, symbol=key.symbol)
            self._failed(request, f"history unavailable: {type(error).__name__}")
            return
        t0, received_at = self._monotonic(), self._clock()
        _log_gap(key, stored, observations)
        log.info("history_fetched", provider=key.provider, symbol=key.symbol,
                 interval_seconds=key.interval_seconds, stored_bars=len(stored),
                 observations=len(observations), refresh=request.refresh)
        self._deliver(HistoryLoaded(key, request.series_id, observations, request.refresh, stored,
                                    t0, received_at))

    def _since(self, request: HistoryRequest, stored) -> datetime:
        """Quotes from the end of the newest stored bar or held observation, within the window."""
        window_start = self._clock() - timedelta(minutes=HISTORY_WINDOW_MINUTES)
        newest = stored[-1].end_time if stored else request.after
        return window_start if newest is None else max(window_start, newest)

    def _failed(self, request: HistoryRequest, error: str):
        self._deliver(HistoryFailed(request.key, request.series_id, request.attempt, error, request.refresh))


def _log_gap(key: SeriesKey, stored, observations):
    """A break between the stored bars and Market Data's history stays a gap in the series."""
    if not stored or not observations:
        return
    first = observations[0]
    first_time = first.start_time if isinstance(first, ProviderBar) else first.provider_timestamp
    if first_time - stored[-1].end_time >= timedelta(seconds=max(key.interval_seconds, 60)):
        log.info("history_gap", provider=key.provider, symbol=key.symbol,
                 interval_seconds=key.interval_seconds, stored_until=stored[-1].end_time,
                 market_data_from=first_time)


def retry_delay(attempt: int) -> float:
    if attempt == 0:
        return 0.0
    return min(HISTORY_FIRST_RETRY_SECONDS * 2 ** (attempt - 1), HISTORY_MAX_RETRY_SECONDS)

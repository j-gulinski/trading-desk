"""Counts and recent timings of the runner's work, kept in memory and read outside the loop.

The loop only adds and appends; percentiles are computed when someone reads them, from copies
of the deques.
"""

from collections import deque


class Metrics:
    def __init__(self, window: int):
        self.observations = 0
        self.rejected = 0
        self.bars = 0
        self.signals = 0
        self.latency_us: deque[int] = deque(maxlen=window)
        self.strategy_update_us: deque[int] = deque(maxlen=window)

    def signal(self, latency_us: int, strategy_update_us: int, streamed: bool):
        self.signals += 1
        if streamed:
            self.latency_us.append(latency_us)
            self.strategy_update_us.append(strategy_update_us)

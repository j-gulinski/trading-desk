"""Rolling-window indicators over the last n prices: SMA, sample standard deviation, Bollinger, Donchian."""

import math
from collections import deque

RESYNC_EVERY = 1000


class RollingMean:
    """SMA(n): the mean of the last n prices, ready from bar n - 1 (bars counted from 0)."""

    def __init__(self, n: int):
        if n < 1:
            raise ValueError("window must be at least 1")
        self.n = n
        self.window: deque[float] = deque(maxlen=n)
        self.bars = 0
        self._sum = 0.0

    @property
    def ready(self) -> bool:
        return len(self.window) == self.n

    @property
    def mean(self) -> float:
        """Mean of the prices in the window so far, also while it is filling."""
        return self._sum / len(self.window)

    def update(self, price: float) -> float | None:
        if len(self.window) == self.n:
            self._sum -= self.window[0]
        self.window.append(price)
        self._sum += price
        self.bars += 1
        if self.bars % RESYNC_EVERY == 0:
            self._sum = math.fsum(self.window)
        return self.mean if self.ready else None


class RollingStd:
    """Sample standard deviation (ddof = 1) of the last n prices, ready from bar n - 1."""

    def __init__(self, n: int):
        if n < 2:
            raise ValueError("window must be at least 2")
        self.n = n
        self._mean = RollingMean(n)
        self._m2 = 0.0

    @property
    def ready(self) -> bool:
        return self._mean.ready

    @property
    def mean(self) -> float | None:
        return self._mean.mean if self.ready else None

    def update(self, price: float) -> float | None:
        rolling = self._mean
        if rolling.ready:
            # price replaces the oldest one: m2 changes by (new - old) * (new - mean' + old - mean)
            old, old_mean = rolling.window[0], rolling.mean
            rolling.update(price)
            self._m2 += (price - old) * (price - rolling.mean + old - old_mean)
        else:
            old_mean = rolling.mean if rolling.window else 0.0
            rolling.update(price)
            self._m2 += (price - old_mean) * (price - rolling.mean)
        if rolling.bars % RESYNC_EVERY == 0:
            mean = rolling.mean
            self._m2 = math.fsum((p - mean) ** 2 for p in rolling.window)
        if not self.ready:
            return None
        # Rounding can leave m2 slightly below zero for a flat window.
        return math.sqrt(max(self._m2, 0.0) / (self.n - 1))


class Bollinger:
    """Bollinger(n, k) as (mid, upper, lower): mid = SMA(n), bands k standard deviations away."""

    def __init__(self, n: int, k: float):
        self.n = n
        self.k = k
        self._std = RollingStd(n)

    @property
    def ready(self) -> bool:
        return self._std.ready

    def update(self, price: float) -> tuple[float, float, float] | None:
        std = self._std.update(price)
        if std is None:
            return None
        mid = self._std.mean
        return mid, mid + self.k * std, mid - self.k * std


class RollingExtremes:
    """Donchian channel (upper, lower) = max and min of the n PREVIOUS prices, ready from bar n."""

    def __init__(self, n: int):
        if n < 1:
            raise ValueError("window must be at least 1")
        self.n = n
        self._max: deque[tuple[int, float]] = deque()
        self._min: deque[tuple[int, float]] = deque()
        self._bar = -1

    @property
    def ready(self) -> bool:
        return self._bar >= self.n

    def update(self, price: float) -> tuple[float, float] | None:
        self._bar += 1
        bar, first = self._bar, self._bar - self.n
        while self._max and self._max[0][0] < first:
            self._max.popleft()
        while self._min and self._min[0][0] < first:
            self._min.popleft()
        channel = (self._max[0][1], self._min[0][1]) if bar >= self.n else None
        while self._max and self._max[-1][1] <= price:
            self._max.pop()
        self._max.append((bar, price))
        while self._min and self._min[-1][1] >= price:
            self._min.pop()
        self._min.append((bar, price))
        return channel

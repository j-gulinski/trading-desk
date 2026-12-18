"""Rescan each window. For smoothing, keep the exact prefix up to the window."""

import math
from collections import deque
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from strategy_service.strategies import (
    bollinger_reversion, donchian_breakout, ema_crossover, rsi_reversion, sma_crossover,
)


class Mean:
    def __init__(self, n):
        self.window = deque(maxlen=n)

    def update(self, price):
        self.window.append(price)
        if len(self.window) == self.window.maxlen:
            return sum(self.window) / len(self.window)


class Std(Mean):
    def update(self, price):
        self.mid = super().update(price)
        if self.mid is not None:
            mean = self.mid
            variance = sum((x - mean) ** 2 for x in self.window) / (len(self.window) - 1)
            return math.sqrt(variance)


class Bands(Std):
    def __init__(self, n, k):
        super().__init__(n)
        self.k = k

    def update(self, price):
        std = super().update(price)
        if std is not None:
            width = self.k * std
            return self.mid, self.mid + width, self.mid - width


class Channel(Mean):
    def update(self, price):
        window = self.window
        result = (max(window), min(window)) if len(window) == window.maxlen else None
        window.append(price)
        return result


class Ema:
    def __init__(self, span):
        self.window = deque(maxlen=span)
        self.alpha = 2 / (span + 1)
        self.prefix = None

    def update(self, price):
        window, alpha = self.window, self.alpha
        if self.prefix is None:
            self.prefix = price
        if len(window) == window.maxlen:
            self.prefix += alpha * (window[0] - self.prefix)
        window.append(price)
        if len(window) == window.maxlen:
            value = self.prefix
            for x in window:
                value += alpha * (x - value)
            return value


class Rsi:
    def __init__(self, n):
        self.window = deque(maxlen=n)
        self.alpha = 1 / n
        self.previous = None
        self.prefix = None

    def update(self, price):
        previous, self.previous = self.previous, price
        if previous is None:
            return None
        delta = price - previous
        change = (delta, 0.) if delta > 0 else (0., -delta)
        window, alpha = self.window, self.alpha
        if self.prefix is None:
            self.prefix = change
        if len(window) == window.maxlen:
            gain, loss = self.prefix
            up, down = window[0]
            self.prefix = gain + alpha * (up - gain), loss + alpha * (down - loss)
        window.append(change)
        if len(window) < window.maxlen:
            return None
        gain, loss = self.prefix
        for up, down in window:
            gain += alpha * (up - gain)
            loss += alpha * (down - loss)
        if not loss:
            return 100. if gain else 50.
        return 100 - 100 / (1 + gain / loss)


@contextmanager
def installed():
    # Keep the production strategy rules. Only substitute their indicator constructors.
    with ExitStack() as stack:
        stack.enter_context(patch.object(sma_crossover, "RollingMean", Mean))
        stack.enter_context(patch.object(ema_crossover, "Ema", Ema))
        stack.enter_context(patch.object(donchian_breakout, "RollingExtremes", Channel))
        stack.enter_context(patch.object(bollinger_reversion, "Bollinger", Bands))
        stack.enter_context(patch.object(rsi_reversion, "Rsi", Rsi))
        yield


if __name__ == "__main__":
    from strategy_service.main import main

    with installed():
        main()

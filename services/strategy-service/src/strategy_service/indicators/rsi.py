"""Relative strength index with Wilder smoothing (EMA with alpha = 1 / n)."""


class Rsi:
    """RSI(n) = 100 - 100 / (1 + avg_gain / avg_loss), ready from bar n.

    Changes start at bar 1; the averages start from the first change and are then smoothed.
    Without losses RSI is 100, and with neither gains nor losses it is 50.
    """

    def __init__(self, n: int):
        if n < 1:
            raise ValueError("window must be at least 1")
        self.n = n
        self.alpha = 1 / n
        self._previous = 0.0
        self._avg_gain = 0.0
        self._avg_loss = 0.0
        self._bars = 0

    @property
    def ready(self) -> bool:
        return self._bars > self.n

    def update(self, price: float) -> float | None:
        if self._bars:
            change = price - self._previous
            gain = change if change > 0 else 0.0
            loss = -change if change < 0 else 0.0
            if self._bars == 1:
                self._avg_gain, self._avg_loss = gain, loss
            else:
                self._avg_gain += self.alpha * (gain - self._avg_gain)
                self._avg_loss += self.alpha * (loss - self._avg_loss)
        self._previous = price
        self._bars += 1
        if not self.ready:
            return None
        if self._avg_loss == 0:
            return 100.0 if self._avg_gain > 0 else 50.0
        return 100 - 100 / (1 + self._avg_gain / self._avg_loss)

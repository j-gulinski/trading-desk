"""Exponential moving average with alpha = 2 / (span + 1), as pandas ewm(adjust=False)."""


class Ema:
    """ema[0] = price[0]; ema[t] = ema[t-1] + alpha * (price[t] - ema[t-1]).

    The value exists from the first bar, but the reference masks it until bar span - 1,
    so update returns None before then.
    """

    def __init__(self, span: int):
        if span < 1:
            raise ValueError("span must be at least 1")
        self.span = span
        self.alpha = 2 / (span + 1)
        self._value = 0.0
        self._bars = 0

    @property
    def ready(self) -> bool:
        return self._bars >= self.span

    def update(self, price: float) -> float | None:
        if self._bars == 0:
            self._value = price
        else:
            self._value += self.alpha * (price - self._value)
        self._bars += 1
        return self._value if self.ready else None

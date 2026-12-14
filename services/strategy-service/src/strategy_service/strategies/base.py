"""Shared strategy state, the moving-average crossover and parameter checks."""

import math
from abc import ABC, abstractmethod
from enum import StrEnum


class SignalState(StrEnum):
    WAIT = "WAIT"
    FLAT = "FLAT"
    LONG = "LONG"


WARMUP_COMPLETE = "WARMUP_COMPLETE"


class Strategy(ABC):
    """Each subclass names the reasons for its entry and exit conditions.

    `reason` explains the current state: it changes only together with the state and is None
    during WAIT. The first ready bar with neither condition becomes FLAT with WARMUP_COMPLETE.
    """

    enter_reason: str
    exit_reason: str

    def __init__(self, required_bars: int):
        self.required_bars = required_bars
        self.bars_seen = 0
        self.state = SignalState.WAIT
        self.reason: str | None = None
        self.indicators: dict[str, float | None] = {}

    def update(self, close: float) -> SignalState:
        conditions = self._conditions(close)
        self.bars_seen += 1
        if conditions is None:
            return self.state

        enter, exit_ = conditions
        if enter:
            self._move(SignalState.LONG, self.enter_reason)
        elif exit_:
            self._move(SignalState.FLAT, self.exit_reason)
        elif self.state == SignalState.WAIT:
            self._move(SignalState.FLAT, WARMUP_COMPLETE)
        return self.state

    def _move(self, state: SignalState, reason: str):
        if state != self.state:
            self.state = state
            self.reason = reason

    @abstractmethod
    def _conditions(self, close: float) -> tuple[bool, bool] | None:
        """Advance indicators and return (enter, exit), or None during warm-up."""


class Crossover(Strategy):
    """LONG while the fast average is above the slow one, FLAT otherwise."""

    def __init__(self, fast: int, slow: int, average, prefix: str):
        if type(fast) is not int or type(slow) is not int or not 1 <= fast < slow:
            raise ValueError("windows must be integers with 1 <= fast < slow")
        super().__init__(slow)
        self.fast = average(fast)
        self.slow = average(slow)
        self._fast_key = f"{prefix}_fast"
        self._slow_key = f"{prefix}_slow"

    def _conditions(self, close):
        fast = self.fast.update(close)
        slow = self.slow.update(close)
        self.indicators = {self._fast_key: fast, self._slow_key: slow}
        if fast is None or slow is None:
            return None
        return fast > slow, fast <= slow


def check_window(window: int, minimum: int = 1):
    if type(window) is not int or window < minimum:
        raise ValueError(f"window must be an integer of at least {minimum}")


def is_number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)

import time
from collections.abc import Iterable

from strategy_service.strategies import SignalState, Strategy, create_strategy
from strategy_service.strategies.base import is_number

MAX_REPLAY_PRICES = 1_000_000


def replay(strategy_type: str, prices: Iterable[float], params: dict | None = None) -> list[SignalState]:
    strategy = create_strategy(strategy_type, params)
    return [strategy.update(close) for close in prices]


def replay_summary(strategy: Strategy, prices) -> dict:
    """The states of `strategy` over `prices`, how often its state changed, the index of the first
    state that is not WAIT and how long the loop took. Raises ValueError unless prices is a list
    of 1 to MAX_REPLAY_PRICES finite positive numbers."""
    if not isinstance(prices, list) or not 1 <= len(prices) <= MAX_REPLAY_PRICES:
        raise ValueError(f"prices must be a list of 1 to {MAX_REPLAY_PRICES:,} numbers")
    if not all(_valid_price(price) for price in prices):
        raise ValueError("prices must be finite positive numbers")
    previous = strategy.state
    started = time.perf_counter_ns()
    states = [strategy.update(close) for close in prices]
    elapsed_us = (time.perf_counter_ns() - started) // 1_000
    changes = sum(before != after for before, after in zip([previous, *states], states))
    ready_from = next((index for index, state in enumerate(states) if state != SignalState.WAIT), None)
    return {"states": states, "changes": changes, "ready_from": ready_from, "elapsed_us": elapsed_us}


def _valid_price(price) -> bool:
    try:
        return is_number(price) and price > 0
    except OverflowError:
        return False

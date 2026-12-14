from collections.abc import Iterable

from strategy_service.strategies import SignalState, create_strategy


def replay(strategy_type: str, prices: Iterable[float], params: dict | None = None) -> list[SignalState]:
    strategy = create_strategy(strategy_type, params)
    return [strategy.update(close) for close in prices]

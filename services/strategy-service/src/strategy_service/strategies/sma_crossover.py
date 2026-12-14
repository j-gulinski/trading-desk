from strategy_service.indicators.rolling import RollingMean
from strategy_service.strategies.base import Crossover
from strategy_service.strategies.registry import register


@register("sma_crossover")
class SmaCrossover(Crossover):
    enter_reason = "SMA_FAST_ABOVE_SLOW"
    exit_reason = "SMA_FAST_NOT_ABOVE_SLOW"

    def __init__(self, fast: int = 20, slow: int = 50):
        super().__init__(fast, slow, RollingMean, "sma")

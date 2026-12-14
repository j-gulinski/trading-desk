from strategy_service.indicators.ema import Ema
from strategy_service.strategies.base import Crossover
from strategy_service.strategies.registry import register


@register("ema_crossover")
class EmaCrossover(Crossover):
    enter_reason = "EMA_FAST_ABOVE_SLOW"
    exit_reason = "EMA_FAST_NOT_ABOVE_SLOW"

    def __init__(self, fast: int = 12, slow: int = 26):
        super().__init__(fast, slow, Ema, "ema")

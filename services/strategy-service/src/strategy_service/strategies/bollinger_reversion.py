from strategy_service.indicators.rolling import Bollinger
from strategy_service.strategies.base import Strategy, check_window, is_number
from strategy_service.strategies.registry import register


@register("bollinger_reversion")
class BollingerReversion(Strategy):
    enter_reason = "BOLLINGER_PRICE_BELOW_LOWER"
    exit_reason = "BOLLINGER_PRICE_ABOVE_MID"

    def __init__(self, window: int = 20, k: float = 2.0):
        check_window(window, minimum=2)
        if not is_number(k) or k <= 0:
            raise ValueError("k must be a positive number")
        super().__init__(window)
        self.bands = Bollinger(window, k)

    def _conditions(self, close):
        bands = self.bands.update(close)
        if bands is None:
            return None
        mid, upper, lower = bands
        self.indicators = {"mid": mid, "upper": upper, "lower": lower}
        return close < lower, close > mid

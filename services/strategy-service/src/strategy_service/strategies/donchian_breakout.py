from strategy_service.indicators.rolling import RollingExtremes
from strategy_service.strategies.base import Strategy, check_window
from strategy_service.strategies.registry import register


@register("donchian_breakout")
class DonchianBreakout(Strategy):
    enter_reason = "DONCHIAN_PRICE_ABOVE_UPPER"
    exit_reason = "DONCHIAN_PRICE_BELOW_LOWER"

    def __init__(self, window: int = 20):
        check_window(window)
        super().__init__(window + 1)
        self.channel = RollingExtremes(window)

    def _conditions(self, close):
        channel = self.channel.update(close)
        if channel is None:
            return None
        upper, lower = channel
        self.indicators = {"upper": upper, "lower": lower}
        return close > upper, close < lower

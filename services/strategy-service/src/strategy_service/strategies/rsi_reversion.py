from strategy_service.indicators.rsi import Rsi
from strategy_service.strategies.base import Strategy, check_window, is_number
from strategy_service.strategies.registry import register


@register("rsi_reversion")
class RsiReversion(Strategy):
    enter_reason = "RSI_BELOW_OVERSOLD"
    exit_reason = "RSI_ABOVE_EXIT"

    def __init__(self, window: int = 14, oversold: float = 30, exit_at: float = 50):
        check_window(window)
        if not is_number(oversold) or not is_number(exit_at) or not 0 <= oversold < exit_at <= 100:
            raise ValueError("RSI thresholds must satisfy 0 <= oversold < exit_at <= 100")
        super().__init__(window + 1)
        self.rsi = Rsi(window)
        self.oversold = oversold
        self.exit_at = exit_at

    def _conditions(self, close):
        value = self.rsi.update(close)
        self.indicators = {"rsi": value}
        if value is None:
            return None
        return value < self.oversold, value > self.exit_at
